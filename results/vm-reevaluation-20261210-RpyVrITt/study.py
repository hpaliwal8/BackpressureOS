"""Run the frozen VM replication as the workspace owner, stopping at any failed gate."""
import csv
import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import traceback

OUT = Path(__file__).resolve().parent
ROOT = OUT.parent.parent
PYTHON = "/usr/bin/python3"
ANALYSIS = (OUT / "analysis-env-path.txt").read_text().strip()
FREEZE = json.loads((OUT / "freeze.json").read_text())
STAGES = OUT / "stages.jsonl"


def utc():
    return datetime.datetime.now(datetime.UTC).isoformat()


def record(**fields):
    with STAGES.open("a") as stream:
        stream.write(json.dumps({"utc": utc(), **fields}) + "\n")
        stream.flush()
        os.fsync(stream.fileno())


def verify_build():
    for name, expected in (FREEZE["source_sha256"] | FREEZE["binary_sha256"]).items():
        if hashlib.sha256((ROOT / name).read_bytes()).hexdigest() != expected:
            raise RuntimeError(f"Frozen study input changed: {name}")


def observe_guest(stop):
    with (OUT / "guest-load.csv").open("x", buffering=1) as stream:
        writer = csv.writer(stream)
        writer.writerow(["utc", "monotonic_ns", "load1", "load5", "load15"])
        while True:
            writer.writerow([utc(), time.monotonic_ns(), *os.getloadavg()])
            if stop.wait(30):
                return


def step(name, python, script, *arguments):
    verify_build()
    command = [python, str(ROOT / "scripts" / script), *map(str, arguments)]
    record(stage=name, event="start", command=command)
    with (OUT / (name + ".log")).open("x") as log:
        result = subprocess.run(command, cwd=ROOT, stdin=subprocess.DEVNULL,
                                stdout=log, stderr=subprocess.STDOUT)
    record(stage=name, event="exit", returncode=result.returncode)
    result.check_returncode()


def main():
    if os.geteuid() == 0 or STAGES.exists():
        raise RuntimeError("Use a fresh study directory and the ordinary workspace owner.")
    os.sched_setaffinity(0, {4})
    os.environ["MPLCONFIGDIR"] = str(Path(ANALYSIS).parents[2] / "mpl")
    stop = threading.Event()
    observer = threading.Thread(target=observe_guest, args=(stop,))
    observer.start()
    try:
        calibration, pilot, evaluation = [OUT / role for role in ("calibration", "pilot", "evaluation")]
        constants = calibration / "selected-constants.json"
        repetitions = pilot / "repetition-plan.json"
        step("calibration-run", PYTHON, "run_campaign.py", "--plan", calibration / "plan.json")
        step("calibration-selection", PYTHON, "select_calibration.py", "--plan", calibration / "plan.json", "--output", constants)
        for role, directory in (("pilot", pilot), ("evaluation", evaluation)):
            blocks = FREEZE["pilot_blocks"] if role == "pilot" else json.loads(repetitions.read_text())["blocks_per_regime"]
            step(role + "-prepare", PYTHON, "prepare_campaign.py", "--role", role, "--blocks", blocks,
                 "--seed-offset", FREEZE["seed_offset"], "--constants", constants, "--output", directory)
            step(role + "-run", PYTHON, "run_campaign.py", "--plan", directory / "plan.json")
            if role == "pilot":
                step("pilot-repetitions", PYTHON, "plan_repetitions.py", "--plan", pilot / "plan.json", "--output", repetitions)
        step("evaluation-analysis", ANALYSIS, "analyze_campaign.py", "--plan", evaluation / "plan.json",
             "--output", evaluation / "analysis")
        step("evaluation-diagnostics", ANALYSIS, "summarize_diagnostics.py", "--plan", evaluation / "plan.json",
             "--analysis", evaluation / "analysis/analysis.json", "--output", evaluation / "diagnostics")
        record(event="study_complete")
    except BaseException:
        record(event="study_stopped", error=traceback.format_exc())
        raise
    finally:
        stop.set()
        observer.join()


if __name__ == "__main__":
    main()
