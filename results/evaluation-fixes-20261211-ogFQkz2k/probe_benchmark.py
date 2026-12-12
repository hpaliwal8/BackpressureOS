"""Repeat the pre-fix syscall and wakeup probes. Pass a fresh destination on rerun."""
import argparse
import csv
import difflib
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DRIVER = ROOT / "results/measurement-audit-20261211-1ocdDmuu/diagnose.py"
spec = importlib.util.spec_from_file_location("audit_driver", DRIVER)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def csv_rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def verify_admissions(run, expected):
    intended = csv_rows(run / "requests.arrivals.csv")
    admissions = csv_rows(run / "requests.admissions.csv")
    finished = csv_rows(run / "requests.completions.csv")
    if not len(intended) == len(admissions) == len(finished) == expected:
        raise ValueError("incomplete request journals")
    previous_admission = 0
    for index, (a, b, c) in enumerate(zip(intended, admissions, finished)):
        if not a["id"] == b["id"] == c["id"] == str(index):
            raise ValueError(f"request ID mismatch at {index}")
        attempt, admission = int(b["attempted_ns"]), int(b["admitted_ns"])
        if not (int(a["intended_ns"]) <= attempt <= admission <= int(c["finished_ns"])
                and previous_admission <= attempt):
            raise ValueError(f"request time mismatch at {index}")
        previous_admission = admission
    return expected


def targeted_wakes(out):
    source_path = ROOT / "crates/bpos-benchmark/src/main.rs"
    original = source_path.read_text()
    wait = "s = self.data_ready[stage].wait(s).unwrap();"
    source = audit.replace(original, "struct Pipeline {", """static WAITS: [AtomicU64;3] = [const { AtomicU64::new(0) }; 3];
static EMPTY: [AtomicU64;3] = [const { AtomicU64::new(0) }; 3];
struct Pipeline {""")
    source = audit.replace(source, wait, wait + """
            WAITS[stage].fetch_add(1, Ordering::Relaxed);
            if s.queues[stage].is_empty() && !s.closed[stage] {
                EMPTY[stage].fetch_add(1, Ordering::Relaxed);
            }""")
    source = audit.replace(source, "    let ack_timeout_ms =", '''    eprintln!("input_wait_returns={:?} empty_open_returns={:?}", WAITS.each_ref().map(|x| x.load(Ordering::Relaxed)), EMPTY.each_ref().map(|x| x.load(Ordering::Relaxed)));
    let ack_timeout_ms =''')
    (out / "wake-instrumentation.diff").write_text("".join(difflib.unified_diff(
        original.splitlines(True), source.splitlines(True), "benchmark.rs", "instrumented.rs")))
    with tempfile.TemporaryDirectory(prefix="bpos-wake-build-") as tmp:
        tmp = Path(tmp)
        binary, ipc, rust = tmp / "wake-probe", tmp / "libbpos_ipc.rlib", tmp / "instrumented.rs"
        rust.write_text(source)
        commands = [
            ["rustc", "--edition=2021", "--crate-type=rlib", "--crate-name", "bpos_ipc",
             "-C", "opt-level=3", str(ROOT / "crates/bpos-ipc/src/lib.rs"), "-o", str(ipc)],
            ["rustc", "--edition=2021", "-C", "opt-level=3", str(rust), "--extern",
             f"bpos_ipc={ipc}", "-o", str(binary)],
        ]
        (out / "wake-build.json").write_text(json.dumps(commands, indent=2) + "\n")
        for command in commands:
            subprocess.run(command, cwd=ROOT, check=True, timeout=60)
        binary_sha = digest(binary)
        audit.trial("targeted", binary, audit.TRACE)
    text = (out / "targeted/benchmark.log").read_text()
    match = re.search(r"^input_wait_returns=(\[.*?\]) empty_open_returns=(\[.*?\])$", text, re.M)
    return {"binary_sha256": binary_sha, "input_wait_returns": json.loads(match[1]),
            "empty_open_returns": json.loads(match[2]),
            "ordered_admissions": verify_admissions(out / "targeted", 1890)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    audit.OUT = out
    os.sched_setaffinity(0, {0, 1, 4})
    with audit.validation_lock():
        initial = audit.state()
        if initial["state"] != "disabled":
            raise RuntimeError("another scheduler is active")
        inputs = [DRIVER, audit.BENCH, audit.CONTROLLER, audit.SMALL, audit.TRACE,
                  ROOT / "crates/bpos-benchmark/src/main.rs", ROOT / "crates/bpos-controller/src/main.rs",
                  ROOT / "crates/bpos-ipc/src/lib.rs", ROOT / "crates/bpos-policy/src/lib.rs"]
        source_diff = subprocess.check_output(["git", "diff", "HEAD", "--", "crates/bpos-benchmark",
                                              "crates/bpos-controller", "crates/bpos-policy", "crates/bpos-ipc"], cwd=ROOT)
        (out / "source.diff").write_bytes(source_diff)
        metadata = {"state_before": initial, "probe_sha256": digest(Path(__file__)),
                    "hashes": {str(p.relative_to(ROOT)): digest(p) for p in inputs},
                    "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
                    "release_build": ["cargo", "build", "--release", "--locked", "--offline",
                                      "-p", "bpos-benchmark", "-p", "bpos-controller"]}
        (out / "inputs.json").write_text(json.dumps(metadata, indent=2) + "\n")
        shutil.copyfile(audit.SMALL, out / "90-requests.csv")
        shutil.copyfile(audit.TRACE, out / "block-23-contended.csv")
        audit.trial("writes", audit.BENCH, audit.SMALL, traced=True)
        writes = json.loads((out / "writes/writes.json").read_text())
        wake = targeted_wakes(out)
        result = {"write_counts": writes, "trace_ordered_admissions": verify_admissions(out / "writes", 90),
                  "targeted_wakes": wake, "state_after": audit.state()}
        (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
