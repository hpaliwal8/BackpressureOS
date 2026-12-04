import collections
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

root = Path(__file__).parent
checkout = root / "checkout"
sys.path.insert(0, str(checkout / "scripts"))
from analyze_integration import corroborated_nice_exit, frames_from_rows

runs = root / "regressions"
runs.mkdir()
available = sorted(os.sched_getaffinity(0))
control_cpu, worker_cpu = map(str, available[:2])
release = checkout / "target/release"
summary = {}
QUALIFIED = {"healthy", "generation_reset", "counter_reset", "cold_start", "terminal"}


def rows(file):
    with file.open() as f:
        return list(csv.DictReader(f))


def run(name, *, jobs=10, rate=200, delay=100, observer=20, mode=None, backend="dry",
        interval=20, ttl=250, expected_exit=0, trace=False):
    directory = runs / name
    directory.mkdir()
    telemetry = Path("/dev/shm") / f"bpos-review-{os.getpid()}-{name}"
    benchmark = [
        str(release / "bpos-benchmark"), "--jobs", str(jobs), "--ops-per-ms", "1",
        "--rate", str(rate), "--delay-ms", str(delay), "--observer-ms", str(observer),
        "--telemetry", str(telemetry), "--csv", str(directory / "requests.csv"),
        "--generator-cpu", control_cpu, "--worker-cpus", worker_cpu,
    ]
    controller = None
    commands = []
    if mode is not None:
        benchmark.append("--require-controller")
        controller = [
            str(release / "bpos-controller"), "--mode", mode, "--backend", backend,
            "--control-cpu", control_cpu, "--interval-ms", str(interval),
            "--max-seconds", "18", "--observation-ttl-ms", str(ttl),
            "--static", "750,1000,1250", "--telemetry", str(telemetry),
            "--csv", str(directory / "weights.csv"),
        ]
        if trace and shutil.which("strace"):
            controller = [
                "strace", "-qq", "-e", "trace=setpriority,getpriority",
                "-o", str(directory / "nice.syscalls"),
            ] + controller
        commands.append(controller)
    commands.append(benchmark)
    (directory / "commands.json").write_text(json.dumps(commands, indent=2))
    start = time.monotonic()
    with (directory / "benchmark.log").open("w") as blog, (directory / "controller.log").open("w") as clog:
        cp = subprocess.Popen(controller, cwd=checkout, stdout=clog, stderr=clog) if controller else None
        try:
            if cp:
                time.sleep(0.035)
            bm = subprocess.run(benchmark, cwd=checkout, stdout=blog, stderr=blog, timeout=18)
            ctl_status = cp.wait(timeout=3) if cp else None
        finally:
            if cp is not None and cp.poll() is None:
                cp.terminate()
                cp.wait(timeout=3)
    assert not telemetry.exists(), (directory, telemetry)
    assert bm.returncode == expected_exit, (directory, bm.returncode)
    assert ctl_status in (None, 0), (directory, ctl_status)
    assert len(rows(directory / "requests.arrivals.csv")) == jobs, directory
    assert len(rows(directory / "requests.completions.csv")) == (jobs if expected_exit == 0 else 0), directory
    return directory, round(time.monotonic() - start, 3)


large, elapsed = run("large-journal", jobs=40_000, rate=300_000, delay=100)
first_intended = int(rows(large / "requests.arrivals.csv")[0]["intended_ns"])
first_compute = int(rows(large / "requests.stage-0.csv")[0]["observed_ns"])
summary["large_journal"] = {
    "completed": 40_000,
    "first_stage_lag_ms": (first_compute - first_intended) / 1e6,
    "seconds": elapsed,
}

missed, _ = run("missed-first-arrival", jobs=40_000, rate=300_000, delay=0, expected_exit=1)
assert "arrivals journal missed the first scheduled arrival" in (missed / "benchmark.log").read_text()
summary["missed_start"] = {"intended_rows_retained": 40_000, "completed": 0, "exit": 1}

for interval, jobs, rate, observer in [(2_000, 42, 10, 20), (10_000, 10, 100, 1_000)]:
    slow, elapsed = run(f"ack-{interval}", jobs=jobs, rate=rate, mode="equal", interval=interval,
                        observer=observer)
    weights = rows(slow / "weights.csv")
    assert weights[-1]["health"] == "terminal", slow
    if interval == 2_000:
        assert any(weight["health"] == "healthy" for weight in weights), slow
    summary[f"terminal_ack_{interval}_ms"] = {"completed": jobs, "seconds": elapsed, "healthy_ticks":
        sum(weight["health"] == "healthy" for weight in weights)}

ttl_run, _ = run("ttl-1ms", jobs=700, rate=350, mode="static", interval=1, observer=1, ttl=1)
weights = rows(ttl_run / "weights.csv")
by_health = collections.Counter(row["health"] for row in weights)
assert by_health["healthy"] > 0 and by_health["observation_expired"] > 0, by_health
for row in weights:
    health = row["health"]
    decision, begin, observed = (int(row[column]) for column in ("time_ns", "update_begin_ns", "observed_mono_ns"))
    if health in QUALIFIED:
        assert decision == begin and 0 < observed <= begin and begin - observed <= 1_000_000, row
    if health == "observation_expired":
        assert begin - observed > 1_000_000 and [int(row[f"weight_{i}"]) for i in "abc"] == [1000] * 3
    if 0 < observed <= decision:
        assert abs(float(row["observation_age_ms"]) - (decision - observed) / 1e6) <= 1e-6, row
summary["ttl_1_ms"] = dict(by_health)

nice_skips = syscalls_with_esrch = 0
for attempt in range(1, 81):
    trial, _ = run(f"nice-{attempt:02d}", mode="equal", backend="nice",
                   delay=80, jobs=10, rate=240, interval=1, observer=5, trace=attempt % 2 == 0)
    controls = rows(trial / "weights.csv")
    assert controls[-1]["health"] == "terminal", trial
    frames = frames_from_rows(rows(trial / "requests.observations.csv"))
    by_frame = {(run_id, observed): frame for run_id, observed, frame in frames}
    for ctl in controls:
        if ctl["health"] not in QUALIFIED:
            continue
        frame = by_frame[int(ctl["run_id"]), int(ctl["observed_mono_ns"])]
        for stage, letter in enumerate("abc"):
            if frame[stage]["worker_state"] != "4" and not ctl[f"actual_nice_{letter}"]:
                proof = corroborated_nice_exit(ctl, stage, frames, 10, int(worker_cpu), complete_run=True)
                assert proof is not None, (trial, stage, ctl)
                nice_skips += 1
    trace_file = trial / "nice.syscalls"
    if trace_file.exists():
        syscalls_with_esrch += trace_file.read_text().count(" = -1 ESRCH")
    if attempt >= 30 and nice_skips and (syscalls_with_esrch or not shutil.which("strace")):
        break
assert nice_skips, "The repeated trials never exercised a disappearing nice worker"
summary["nice_worker_exit"] = {
    "trials": attempt, "confirmed_missing_readbacks": nice_skips,
    "esrch_syscalls_in_traced_runs": syscalls_with_esrch,
}
(root / "runtime-verification.json").write_text(json.dumps(summary, indent=2) + "\n")
print(json.dumps(summary, indent=2))
