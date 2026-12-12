"""Run the calibrated VM evaluation through the existing finite campaign and analysis entry points."""
import csv
from datetime import UTC, datetime
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
import time
import traceback

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
FREEZE = json.loads((OUT/'freeze.json').read_text())
PILOT, EVAL = OUT/'pilot', OUT/'evaluation'
CONSTANTS = ROOT / FREEZE['constants_path']
PYTHON = '/usr/bin/python3'
ANALYSIS = FREEZE['analysis_python']
STAGES = OUT/'stages.jsonl'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def record(event, **data):
    with STAGES.open('a') as f:
        f.write(json.dumps(dict(utc=datetime.now(UTC).isoformat(), event=event, **data))+'\n')
        f.flush()
        os.fsync(f.fileno())


def verify_freeze():
    if Path("/proc/sys/kernel/random/boot_id").read_text().strip() != FREEZE["guest_boot_id"]:
        raise RuntimeError("Guest boot changed; preserve this campaign for recovery audit")
    for name, sha in (FREEZE['source_sha256'] | FREEZE['binary_sha256']).items():
        if digest(ROOT/name) != sha:
            raise RuntimeError(f'Frozen input changed: {name}')
    if digest(CONSTANTS) != FREEZE['constants_sha256'] or digest(PILOT/'plan.json') != FREEZE['pilot_plan_sha256']:
        raise RuntimeError('Frozen calibration receipt or pilot plan changed')


def check_plan(directory, role, blocks, previous):
    plan_path = directory/'plan.json'
    plan = json.loads(plan_path.read_bytes())
    modes = 2 if role == 'pilot' else 7
    if (plan['role'] != role or plan['configuration']['blocks'] != blocks or
            len(plan['runs']) != 3 * blocks * modes or plan['binary_sha256'] != FREEZE['binary_sha256']
            or plan['calibration_constants_sha256'] != FREEZE['constants_sha256']
            or plan['configuration']['order_seed'] != FREEZE['order_seeds'][role]
            or (directory/'plan.sha256').read_text().split()[0] != digest(plan_path)):
        raise RuntimeError(f'{role} differs from frozen design')
    manifests = {run['manifest_sha256'] for run in plan['runs']}
    if len(manifests) != 3*blocks or not manifests.isdisjoint(previous):
        raise RuntimeError(f'{role} workload manifests overlap another block or study')
    return manifests


def guest_load(stop):
    with (OUT/'guest-load.csv').open('a', buffering=1, newline='') as f:
        writer = csv.writer(f)
        if f.tell() == 0:
            writer.writerow(['utc','monotonic_ns','load1','load5','load15'])
        while True:
            writer.writerow([datetime.now(UTC).isoformat(),time.monotonic_ns(),*os.getloadavg()])
            if stop.wait(30):
                return


def step(name, tool, *args, python=PYTHON):
    verify_freeze()
    done = any(e.get('stage') == name and e.get('event') == 'exit' and e.get('returncode') == 0
               for e in map(json.loads, STAGES.read_text().splitlines()))
    if done:
        return
    cmd = [python, str(ROOT/'scripts'/tool), *map(str,args)]
    record('start',stage=name,command=cmd)
    with (OUT/f'{name}.log').open('a') as f:
        result = subprocess.run(cmd, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=f, stderr=subprocess.STDOUT)
    record('exit',stage=name,returncode=result.returncode)
    result.check_returncode()


def main():
    if os.geteuid() == 0:
        raise RuntimeError('Only the finite workload runner uses sudo')
    os.sched_setaffinity(0, {4})
    os.environ['MPLCONFIGDIR'] = FREEZE['matplotlib_cache']
    lock = (OUT/'supervisor.lock').open('a')
    fcntl.flock(lock.fileno(),fcntl.LOCK_EX | fcntl.LOCK_NB)
    stop = Event()
    sampler = Thread(target=guest_load, args=(stop,))
    record('supervisor_started',pid=os.getpid(),boot_id=Path('/proc/sys/kernel/random/boot_id').read_text().strip())
    sampler.start()
    try:
        previous = set(FREEZE['previous_manifest_sha256'])
        previous.update(check_plan(PILOT,'pilot',3,previous))
        step('pilot-run','run_campaign.py','--plan',PILOT/'plan.json')
        repetition = PILOT/'repetition-plan.json'
        step('pilot-repetitions','plan_repetitions.py','--plan',PILOT/'plan.json','--output',repetition)
        rep = json.loads(repetition.read_bytes())
        blocks = rep['blocks_per_regime']
        if not 10 <= blocks <= 30 or rep['pilot_plan_sha256'] != FREEZE['pilot_plan_sha256']:
            raise RuntimeError('Pilot repetition decision is inconsistent with frozen plan')
        step('evaluation-prepare','prepare_campaign.py','--role','evaluation','--blocks',blocks,
             '--seed-offset',FREEZE['seed_offset'],'--constants',CONSTANTS,'--output',EVAL)
        check_plan(EVAL,'evaluation',blocks,previous)
        step('evaluation-run','run_campaign.py','--plan',EVAL/'plan.json')
        step('evaluation-analysis','analyze_campaign.py','--plan',EVAL/'plan.json','--output',EVAL/'analysis',python=ANALYSIS)
        if blocks == 30:
            step('evaluation-diagnostics','summarize_diagnostics.py','--plan',EVAL/'plan.json',
                 '--analysis',EVAL/'analysis/analysis.json','--output',EVAL/'diagnostics',python=ANALYSIS)
        record('primary_complete',blocks=blocks,diagnostics_exported=blocks == 30)
    except BaseException:
        record('stopped',error=traceback.format_exc())
        raise
    finally:
        stop.set()
        sampler.join()
        lock.close()


if __name__ == '__main__':
    main()
