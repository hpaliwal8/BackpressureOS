"""Validate the rebooted guest and run a fresh calibration, pilot and held-out campaign."""
import csv
import hashlib
import json
import os
import platform
import subprocess
import sys
import time
import traceback
from datetime import UTC, datetime
from pathlib import Path
from threading import Event, Thread


OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
FROZEN = json.loads((OUT / 'protocol.json').read_bytes())
PYTHON = '/usr/bin/python3'
CAL = OUT / 'calibration'
PILOT = OUT / 'pilot'
CONSTANTS = CAL / 'selected-constants.json'
BOOT = Path('/proc/sys/kernel/random/boot_id')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def record(event, **fields):
    with (OUT / 'setup-stages.jsonl').open('a') as stream:
        stream.write(json.dumps(dict(utc=datetime.now(UTC).isoformat(), event=event, **fields)) + '\n')
        stream.flush()
        os.fsync(stream.fileno())


def check():
    if BOOT.read_text().strip() != FROZEN['guest_boot_id'] or platform.release() != FROZEN['kernel']:
        raise RuntimeError('Guest boot or kernel differs from the replacement design')
    for name, sha in (FROZEN['source_sha256'] | FROZEN['binary_sha256'] | FROZEN['study_tools_sha256']).items():
        if digest(ROOT / name) != sha:
            raise RuntimeError(f'Frozen input changed: {name}')
    if digest(CAL / 'plan.json') != FROZEN['calibration_plan_sha256']:
        raise RuntimeError('Changed calibration plan')


def step(name, command, *, required=True):
    check()
    record('start', stage=name, command=list(map(str, command)))
    with (OUT / f'{name}.log').open('a') as log:
        result = subprocess.run(command, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
    record('exit', stage=name, returncode=result.returncode)
    if required:
        result.check_returncode()
    return result.returncode


def sample_load(stop):
    with (OUT / 'guest-load.csv').open('x', newline='', buffering=1) as stream:
        writer = csv.writer(stream)
        writer.writerow(['utc','monotonic_ns','load1','load5','load15'])
        while True:
            writer.writerow([datetime.now(UTC).isoformat(), time.monotonic_ns(), *os.getloadavg()])
            if stop.wait(30):
                break


def main():
    if os.geteuid() == 0:
        raise RuntimeError('Only finite validation runners use sudo')
    os.sched_setaffinity(0, {4})
    check()
    previous = set(FROZEN['previous_manifest_sha256'])
    cal = read(CAL / 'plan.json')
    manifests = {r['manifest_sha256'] for r in cal['runs']}
    if len(manifests) != 6 or len(cal['runs']) != 48 or not manifests.isdisjoint(previous):
        raise RuntimeError('Replacement calibration overlaps another role or campaign')
    publication = read(OUT / 'publication/verification.json')
    if publication['passed'] is not True or publication['remaining_pins']:
        raise RuntimeError('Post-reboot publication gate failed')
    record('started', kernel=platform.release(), boot_id=FROZEN['guest_boot_id'], pid=os.getpid())
    stop = Event()
    sampler = Thread(target=sample_load, args=(stop,))
    sampler.start()
    try:
        for mode in ('linux', 'full', 'nice'):
            destination = OUT / f'smoke-{mode}'
            cmd = [PYTHON, str(ROOT / 'scripts/run_pipeline.py'), '--manifest', str(OUT / 'smoke.csv'),
                   '--output', str(destination), '--mode', mode, '--worker-cpu', '1', '--control-cpu', '0']
            if mode != 'linux':
                cmd.insert(0, '/usr/bin/sudo')
            if mode == 'full':
                cmd.append('--diagnostics')
            step(f'smoke-{mode}', ['/usr/bin/taskset','-c','0,1',*cmd])
            step(f'smoke-{mode}-analysis', [PYTHON,ROOT/'scripts/analyze_integration.py','--run',destination,
                                            '--output',destination/'integration.json'])
        # A late independent CPU-clock sample invalidates an allocation trial. Retain each full series.
        step('allocation-confirmation', ['/usr/bin/taskset','-c','0,1','/usr/bin/sudo',PYTHON,
              ROOT/'scripts/weight_step.py','--suite','steps','--output',OUT/'steps-confirmation'], required=False)
        step('calibration-run', [PYTHON,ROOT/'scripts/run_campaign.py','--plan',CAL/'plan.json'])
        step('calibration-selection', [PYTHON,ROOT/'scripts/select_calibration.py','--plan',CAL/'plan.json',
                                       '--output',CONSTANTS])
        step('pilot-prepare', [PYTHON,ROOT/'scripts/prepare_campaign.py','--role','pilot','--blocks','3',
              '--seed-offset',str(FROZEN['seed_offset']),'--constants',CONSTANTS,'--output',PILOT])
        current = dict(FROZEN, constants_sha256=digest(CONSTANTS), pilot_plan_sha256=digest(PILOT/'plan.json'),
                       constants_path=str(CONSTANTS.relative_to(ROOT)),
                       previous_manifest_sha256=sorted(previous | manifests),
                       prior_manifest_plan_sha256=FROZEN['prior_manifest_plan_sha256'] |
                               {str((CAL/'plan.json').relative_to(ROOT)): FROZEN['calibration_plan_sha256']})
        with (OUT/'freeze.json').open('x') as stream:
            json.dump(current, stream, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
    finally:
        stop.set()
        sampler.join()
    step('heldout-supervisor', [PYTHON, OUT/'study.py'])
    step('report-and-audit', [PYTHON, OUT/'verify_study.py','--after-primary'])
    record('completed')


if __name__ == '__main__':
    try:
        main()
    except BaseException:
        record('stopped', error=traceback.format_exc())
        raise
