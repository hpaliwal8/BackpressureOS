#!/usr/bin/env python3
"""Run the finite November 13 callback check as root inside the Linux VM."""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import time


ROOT = Path(__file__).resolve().parent.parent
SYSFS = Path("/sys/kernel/sched_ext")


def read_state():
    return {
        "state": (SYSFS / "state").read_text().strip(),
        "ops": (SYSFS / "root/ops").read_text().strip()
        if (SYSFS / "root/ops").exists() else None,
    }


def stop(process):
    if process is not None and process.poll() is None:
        process.send_signal(signal.SIGINT)
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--hold-seconds", type=int, default=0)
    args = parser.parse_args()
    if os.geteuid() != 0:
        parser.error("run this inside the Linux VM with sudo")
    if read_state()["state"] != "disabled":
        parser.error("an existing sched_ext scheduler is active; leave it untouched")
    for name in ("bpos_stage_weights", "bpos_stage_tids"):
        if (Path("/sys/fs/bpf") / name).exists():
            parser.error(f"existing pinned map {name}; investigate its owner first")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    report = {"kernel": os.uname().release, "architecture": os.uname().machine,
              "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    benchmark = [str(ROOT / "target/release/bpos-benchmark"), "--jobs", "75",
                 "--phase-jobs", "25", "--rate", "90", "--capacity", "8",
                 "--delay-ms", "1200", "--worker-cpus", "1,2",
                 "--generator-cpu", "0"]
    loader = trace = None
    try:
        # A conventional Linux baseline with the same offered workload and affinity.
        with (output / "baseline.log").open("w") as log:
            subprocess.run(benchmark + ["--csv", str(output / "baseline_requests.csv")],
                           cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                           timeout=20, check=True)
        report["baseline_command"] = benchmark
        with (output / "trace.log").open("w") as trace_log, \
                (output / "loader.log").open("w") as loader_log:
            trace = subprocess.Popen(["cat", "/sys/kernel/tracing/trace_pipe"],
                                     stdout=trace_log, stderr=subprocess.STDOUT)
            loader = subprocess.Popen([
                str(ROOT / "crates/bpos-loader/target/release/bpos-loader"),
                str(ROOT / "bpf/build/scx_bpos.bpf.o")], cwd=ROOT,
                stdout=loader_log, stderr=subprocess.STDOUT)
            report["loader_pid"] = loader.pid
            for _ in range(50):
                if loader.poll() is not None:
                    raise RuntimeError("loader exited: " + (output / "loader.log").read_text())
                if read_state() == {"state": "enabled", "ops": "bpos"}:
                    break
                time.sleep(0.1)
            else:
                raise RuntimeError("bpos did not become enabled within 5 seconds")
            with (output / "benchmark.log").open("w") as log:
                subprocess.run(benchmark + ["--sched-ext", "--csv",
                               str(output / "custom_requests.csv")], cwd=ROOT,
                               stdout=log, stderr=subprocess.STDOUT, timeout=20, check=True)
            time.sleep(1.2)  # Let the loader publish its next counter sample.
            report["during"] = read_state()
            counters = re.findall(r"enqueue_callbacks=(\d+) running_callbacks=(\d+)",
                                  (output / "loader.log").read_text())
            report["enqueue_callbacks"], report["running_callbacks"] = (
                map(int, counters[-1]) if counters else (0, 0))
            report["registered_workers"] = len(re.findall(
                r"registered stage=\d+ tid=\d+ SCHED_EXT", (output / "benchmark.log").read_text()))
            report["trace_lines"] = [line for line in (output / "trace.log").read_text().splitlines()
                                     if "BackpressureOS enqueue callback" in line]
            report["passed"] = (report["during"] == {"state": "enabled", "ops": "bpos"}
                                and report["registered_workers"] == 3
                                and report["enqueue_callbacks"] > 0
                                and report["running_callbacks"] > 0)
            (output / "live.json").write_text(json.dumps(report, indent=2) + "\n")
            print(json.dumps(report, indent=2), flush=True)
            if not report["passed"]:
                raise RuntimeError("milestone checks failed; see captured evidence")
            time.sleep(max(0, args.hold_seconds))
    finally:
        stop(loader)
        stop(trace)
        report["loader_exit_code"] = loader.returncode if loader else None
        report["after"] = read_state()
        report["remaining_pins"] = [name for name in ("bpos_stage_weights", "bpos_stage_tids")
                                    if (Path("/sys/fs/bpf") / name).exists()]
        (output / "verification.json").write_text(json.dumps(report, indent=2) + "\n")
        print("After cleanup: " + json.dumps(report["after"]), flush=True)
    if report["after"]["state"] != "disabled" or report["remaining_pins"]:
        raise RuntimeError("scheduler cleanup incomplete; inspect verification.json")


if __name__ == "__main__":
    main()
