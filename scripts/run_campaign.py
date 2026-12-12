#!/usr/bin/env python3
"""Execute a frozen, randomized plan serially through the finite pipeline runner.

This process is unprivileged. For privileged trials, run from a terminal using
ordinary sudo authentication for the finite runner.
Plans and every attempted run are retained. A failed attempt stops the campaign.
Flush the launch journal before spawning each trial and flush its evidence
before atomically publishing progress. Resume verifies existing attempts.
These writes happen outside measured workloads. Durability depends on the
VM and storage stack honoring fsync.
"""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import stat
import subprocess
import sys
import tempfile
import time

from analyze_integration import analyze_run
from workload_manifest import FULL_ROTATION_PHASES, frozen_cohorts, frozen_windows_match, scored_bottleneck_changes

ROOT = Path(__file__).resolve().parent.parent
BINARY_PATHS = ('target/release/bpos-benchmark','target/release/bpos-controller',
                'crates/bpos-loader/target/release/bpos-loader','bpf/build/scx_bpos.bpf.o')
DURABILITY = 'fsync-launch-before-spawn-and-evidence-before-status-v2; between-run I/O only'
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def calibration_issue(constants, binaries, *, require_full_rotation=False):
    if (not isinstance(constants, dict) or constants.get('calibration_verified') is not True
            or any(not isinstance(constants.get(k), str) or not constants[k] for k in ('static', 'frozen'))):
        return 'frozen_calibration_constants_missing_or_invalid'
    selected = constants.get('binary_sha256')
    for manifest in (binaries, selected):
        if (not isinstance(manifest, dict) or set(manifest) != set(BINARY_PATHS)
                or any(not isinstance(h, str) or not re.fullmatch(r'[0-9a-f]{64}', h)
                       for h in manifest.values())):
            return 'calibration_binary_manifest_invalid'
    if selected != binaries:
        return 'calibration_binary_hash_mismatch'
    if require_full_rotation:
        changes = constants.get('scored_bottleneck_changes_per_run')
        if not isinstance(changes, list) or any(change not in changes for change in scored_bottleneck_changes(FULL_ROTATION_PHASES)):
            return 'calibration_missing_bottleneck_change'
    return None


def sync_file(path, dir_fd=None):
    fd=os.open(path,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,dir_fd=dir_fd)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(f'not a regular evidence file: {path}')
        os.fsync(fd)
    finally:os.close(fd)


def sync_directory(path):
    fd=os.open(path,DIRECTORY_FLAGS)
    try:os.fsync(fd)
    finally:os.close(fd)


def sync_tree(path, exclude=()):
    """Flush regular files, then directories bottom-up; never follow symlinks."""
    def flush(fd, skipped=()):
        for name in sorted(os.listdir(fd)):
            mode=os.stat(name,dir_fd=fd,follow_symlinks=False).st_mode
            if stat.S_ISDIR(mode):
                if name in skipped:continue
                child=os.open(name,DIRECTORY_FLAGS,dir_fd=fd)
                try:flush(child)
                finally:os.close(child)
            elif stat.S_ISREG(mode) and name not in skipped:
                sync_file(name,dir_fd=fd)
            else:
                raise ValueError(f'non-regular or symlink evidence entry: {name}')
        os.fsync(fd)
    fd=os.open(path,DIRECTORY_FLAGS)
    try:flush(fd,exclude)
    finally:os.close(fd)


def save(path,value):
    """Atomic JSON visibility; pre-replace failures preserve the old status."""
    path=Path(path)
    payload=(json.dumps(value,indent=2,allow_nan=False)+'\n').encode()
    directory=os.open(path.parent,DIRECTORY_FLAGS)
    temporary=None
    try:
        try:mode=os.stat(path.name,dir_fd=directory,follow_symlinks=False).st_mode
        except FileNotFoundError:pass
        else:
            if not stat.S_ISREG(mode):raise ValueError(f'non-regular JSON target: {path}')
        fd,name=tempfile.mkstemp(prefix='.'+path.name+'.',suffix='.tmp',dir=path.parent)
        temporary=Path(name)
        with os.fdopen(fd,'wb') as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary,path)
        temporary=None
        os.fsync(directory)
    finally:
        if temporary is not None:temporary.unlink(missing_ok=True)
        os.close(directory)


def checkpoint_attempt(out):
    """A failed flush propagates: no success status and no next workload."""
    begin=time.monotonic_ns()
    if out.exists() or out.is_symlink():
        sync_tree(out)
        sync_directory(out.parent)  # persist the run-directory entry too
    return time.monotonic_ns()-begin


def ordered_checkpoint_records(status, run_ids):
    """Return the successful prefix shared by resume and offline analysis."""
    records = status.get('records')
    if not isinstance(records, list) or any(not isinstance(record, dict) for record in records):
        raise ValueError('invalid campaign checkpoint records')
    if ([record.get('id') for record in records] != run_ids[:len(records)]
            or any(record.get('passed') is not True for record in records)):
        raise ValueError('campaign checkpoint must record the successful prefix in plan order')
    return records


def load_checkpoint(path, plan_digest, run_ids):
    if path.is_symlink():
        raise ValueError(f'campaign checkpoint is a symlink: {path}')
    try:
        status = json.loads(path.read_bytes())
    except FileNotFoundError:
        return []
    if not isinstance(status, dict) or status.get('plan_sha256') != plan_digest:
        raise ValueError(f'campaign checkpoint differs from the frozen plan: {path}')
    try:
        records = ordered_checkpoint_records(status, run_ids)
    except ValueError as error:
        raise ValueError(f'{error}: {path}') from error
    if status.get('complete') is not (len(records) == len(run_ids)):
        raise ValueError(f'campaign completion flag differs from checkpointed prefix: {path}')
    if status.get('failed_run') is not None:
        raise RuntimeError(f'failed attempt {status["failed_run"]} is recorded in {path}')
    return records


def launch_prefix_length(path, run_ids):
    """Return the plan position reached by an ordered launch journal.

    A recovered attempt with complete evidence can have no launch entry.
    A later launch still commits all earlier run IDs to evidence recovery.
    """
    if path.is_symlink():
        raise ValueError(f'campaign launch journal is a symlink: {path}')
    try:
        stream = path.open('rb')
    except FileNotFoundError:
        return 0
    positions = {run_id: index for index, run_id in enumerate(run_ids, start=1)}
    prefix_length = 0
    with stream:
        for line_number, line in enumerate(stream, start=1):
            location = f'{path}:{line_number}'
            try:
                record = json.loads(line)
            except ValueError as error:
                raise ValueError(f'invalid campaign launch record at {location}') from error
            if (not line.endswith(b'\n') or not isinstance(record, dict)
                    or not isinstance(record.get('id'), str)):
                raise ValueError(f'invalid campaign launch record at {location}')
            position = positions.get(record['id'], 0)
            if position <= prefix_length:
                raise ValueError(f'unknown, duplicate or out-of-order launch at {location}')
            prefix_length = position
    return prefix_length


def verify_existing_attempt(out, spec, plan, checkpoint):
    receipt, integration = out/'verification.json', out/'integration.json'
    if out.is_symlink() or any(path.is_symlink() for path in (receipt, integration)):
        raise ValueError(f'symlink in existing attempt: {out}')
    if not (receipt.is_file() and integration.is_file()):
        raise RuntimeError(f'missing or partial existing attempt preserved: {out}')
    receipt_bytes, integration_bytes = receipt.read_bytes(), integration.read_bytes()
    if checkpoint is not None:
        for file, contents, field in (
            (receipt, receipt_bytes, 'receipt_sha256'),
            (integration, integration_bytes, 'integration_sha256'),
        ):
            if hashlib.sha256(contents).hexdigest() != checkpoint.get(field):
                raise ValueError(f'checkpointed receipt changed: {file}')

    result, checked = json.loads(receipt_bytes), json.loads(integration_bytes)
    if result.get('passed') is not True or checked.get('passed') is not True:
        raise RuntimeError(f'failed existing attempt preserved: {out}')
    config = result.get('configuration', {})
    required = {key: plan['configuration'][key] for key in ('capacity', 'worker_cpu', 'control_cpu', 'timeout')}
    required.update({key: spec[key] for key in ('mode', 'static', 'frozen', 'diagnostics')})
    if ('observer_read_under_lock' in spec or 'observer_read_under_lock' in config):
        required['observer_read_under_lock'] = spec.get('observer_read_under_lock', False)
    if result.get('manifest_sha256') != spec['manifest_sha256'] or any(config.get(k) != v for k, v in required.items()):
        raise ValueError(f'existing attempt differs from frozen spec: {out}')
    if json.loads((out/'binary-sha256.json').read_text()) != plan['binary_sha256']:
        raise ValueError(f'existing attempt used different binaries: {out}')
    archived_sources = json.loads((out/'source-sha256.json').read_text())
    if any(archived_sources.get(name) != value for name, value in plan['runner_source_sha256'].items()):
        raise ValueError(f'existing attempt used different runner sources: {out}')

    # A crash can leave a valid integration receipt before the status append.
    # In either case verify the referenced raw evidence before proceeding.
    inputs = checked.get('input_sha256')
    if not isinstance(inputs, dict) or not inputs:
        raise ValueError(f'existing attempt lacks raw input hashes: {out}')
    for name, expected in inputs.items():
        relative = Path(name)
        raw = out/relative
        if (relative.is_absolute() or '..' in relative.parts or raw.is_symlink()
                or not raw.is_file() or digest(raw) != expected):
            raise ValueError(f'existing raw evidence changed or missing: {raw}')
    return checked


def run(plan_path, limit=None):
    plan_path = Path(plan_path).resolve()
    directory_fd = os.open(plan_path.parent, DIRECTORY_FLAGS)
    try:
        try:
            fcntl.flock(directory_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            raise RuntimeError(f'campaign already has an active driver: {plan_path.parent}') from error
        return _run_locked(plan_path, limit)
    finally:
        os.close(directory_fd)


def run_trial(command, cpus, timeout):
    # Record interruption even during Popen, before there is a child to signal.
    # The finite runner owns its workload and must finish cleanup under our lock.
    interrupted = None

    def request_stop(signum, _frame):
        nonlocal interrupted
        interrupted = signum

    signals = (signal.SIGTERM, signal.SIGINT)
    previous = {sig:signal.signal(sig, request_stop) for sig in signals}
    try:
        child = subprocess.Popen(command, cwd=ROOT, preexec_fn=lambda:os.sched_setaffinity(0,cpus))
        deadline = time.monotonic() + timeout
        try:
            while interrupted is None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(command, timeout)
                try:
                    code = child.wait(timeout=min(remaining, 0.25))
                    break
                except subprocess.TimeoutExpired:
                    continue
            if interrupted is not None:
                raise SystemExit(128 + interrupted)
        except BaseException:
            child.send_signal(signal.SIGTERM)
            child.wait()
            raise
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    if interrupted is not None:
        raise SystemExit(128 + interrupted)
    return code


def _run_locked(plan_path, limit):
    directory=plan_path.parent
    plan_digest=digest(plan_path)
    if (directory/'plan.sha256').read_text().split()[0]!=plan_digest:
        raise ValueError('plan differs from its frozen SHA256')
    plan=json.loads(plan_path.read_text())
    if not plan.get('frozen_before_execution'):
        raise ValueError('plan must be explicitly frozen before execution')
    expected=plan.get('binary_sha256')
    if plan.get('role') in ('pilot', 'evaluation'):
        constants = plan.get('calibration_constants')
        issue = calibration_issue(constants, expected,
            require_full_rotation=plan['configuration'].get('require_full_bottleneck_rotation', False))
        if issue:
            raise ValueError(issue)
        if any(spec.get(k) != constants[k] for spec in plan['runs'] for k in ('static', 'frozen')):
            raise ValueError('run controls differ from frozen calibration')
    source_expected=plan['runner_source_sha256']
    for p,h in source_expected.items():
        if digest(ROOT/p)!=h:raise ValueError(f'runner source changed after freeze: {p}')
    if not isinstance(expected, dict) or set(expected)!=set(BINARY_PATHS):raise ValueError('freeze must include all four binaries')
    ids=[s['id'] for s in plan['runs']]
    if not ids or len(set(ids))!=len(ids) or any(not re.fullmatch(r'[A-Za-z0-9_-]+',s) for s in ids):
        raise ValueError('plan requires at least one run and unique safe run IDs')
    if any(digest(ROOT/p)!=h for p,h in expected.items()):
        raise ValueError('binary changed after plan freeze; preserve plan and investigate')
    # Preflight the entire generated workload before launching the first run.
    # Standalone smoke plans can instead specify only an immutable manifest.
    config = plan['configuration']
    has_design = (plan.get('role') in ('pilot', 'evaluation') or
                  bool({'rates','phases','phase_seconds','jitter_fraction','ops_per_ms'} & config.keys()))
    cohorts_by_manifest = {}
    for spec in plan['runs']:
        if has_design or 'regime' in spec:
            key = (spec['manifest'], spec['manifest_sha256'], spec.get('regime'))
            if key not in cohorts_by_manifest:
                path = (directory/key[0]).resolve()
                if not path.is_relative_to(directory) or digest(path) != key[1]:
                    raise ValueError('invalid or changed frozen manifest')
                cohorts_by_manifest[key] = frozen_cohorts(path,config,key[2])
    status_path = directory/'campaign-status.json'
    journal = directory/'execution.jsonl'
    # Flush plan, manifests, original/source-plan provenance and their directory
    # entries before any workload. Only unrecorded successes get new checkpoints.
    sync_tree(directory,exclude=('runs',))
    sync_directory(directory.parent)
    records = load_checkpoint(status_path, plan_digest, ids)
    launched_prefix = launch_prefix_length(journal, ids)
    os.sched_setaffinity(0,{plan['configuration']['control_cpu']})
    attempted=0
    for index, spec in enumerate(plan['runs']):
        if digest(plan_path)!=plan_digest:raise ValueError('plan changed during execution')
        if any(digest(ROOT/p)!=h for p,h in source_expected.items()):
            raise ValueError('runner source changed during campaign')
        manifest=(directory/spec['manifest']).resolve()
        if not manifest.is_relative_to(directory) or digest(manifest)!=spec['manifest_sha256']:
            raise ValueError('invalid or changed frozen manifest')
        cohorts = cohorts_by_manifest.get((spec['manifest'],spec['manifest_sha256'],spec.get('regime')))
        out=directory/'runs'/spec['id']
        receipt=out/'verification.json'
        integration=out/'integration.json'
        checkpoint = records[index] if index < len(records) else None
        if checkpoint is not None or index < launched_prefix or out.exists() or out.is_symlink():
            checked = verify_existing_attempt(out, spec, plan, checkpoint)
        else:
            if limit is not None and attempted>=limit:break
            if any(digest(ROOT/p)!=h for p,h in expected.items()):
                raise ValueError('binary changed during campaign')
            cmd=['/usr/bin/python3',str(ROOT/'scripts/run_pipeline.py'),
                 '--manifest',str(manifest),'--output',str(out),'--mode',spec['mode'],
                 '--capacity',str(plan['configuration']['capacity']),
                 '--worker-cpu',str(plan['configuration']['worker_cpu']),
                 '--control-cpu',str(plan['configuration']['control_cpu']),
                 '--timeout',str(plan['configuration']['timeout']),
                 '--static',spec['static'],'--frozen',spec['frozen']]
            if spec['mode']!='linux':cmd.insert(0,'/usr/bin/sudo')
            if spec['diagnostics']:cmd.append('--diagnostics')
            if spec.get('observer_read_under_lock',False):cmd.append('--observer-read-under-lock')
            print(json.dumps({'starting':spec['id'],'index':len(records)+1,'total':len(plan['runs'])}),flush=True)
            with journal.open('a', encoding='utf-8') as log:
                log.write(json.dumps({'id':spec['id'],'command':cmd,'started_ns':time.monotonic_ns()})+'\n')
                log.flush()
                os.fsync(log.fileno())
            sync_directory(directory)
            child_cpus={plan['configuration']['control_cpu'],plan['configuration']['worker_cpu']}
            code=run_trial(cmd,child_cpus,plan['configuration']['timeout']+60)
            attempted+=1
            result=json.loads(receipt.read_text()) if receipt.exists() else {'passed':False}
            try:checked=analyze_run(out)
            except Exception as e:checked={'passed':False,'error':str(e)}
            if out.exists():save(integration,checked)
            if code or not result.get('passed') or not checked.get('passed'):
                checkpoint_attempt(out)
                save(status_path,{'complete':False,'failed_run':spec['id'],
                     'records':records,'plan_sha256':plan_digest,'durability':DURABILITY})
                raise RuntimeError(f'run failed; raw evidence preserved: {out}')
        gate_error = None
        if spec['diagnostics'] and not checked.get('full_integration_verified'):
            gate_error = 'diagnostic integration gate failed'
        if cohorts is not None and (checked.get('manifest_sha256') != spec['manifest_sha256'] or
                                    not frozen_windows_match(cohorts, checked.get('completion'))):
            gate_error = 'completed workload differs from frozen design'
        if gate_error:
            if checkpoint is None:
                checkpoint_attempt(out)
                save(status_path,{'complete':False,'failed_run':spec['id'],
                     'records':records,'plan_sha256':plan_digest,'durability':DURABILITY})
            raise RuntimeError(f'{gate_error}: {out}')
        if checkpoint is not None:
            continue
        checkpoint_ns=checkpoint_attempt(out)
        records.append({'id':spec['id'],'passed':True,'receipt_sha256':digest(receipt),
                        'integration_sha256':digest(integration),'evidence_checkpoint_ns':checkpoint_ns})
        save(status_path,{'complete':len(records)==len(plan['runs']),
             'records':records,'plan_sha256':plan_digest,'durability':DURABILITY})
    return len(records)==len(plan['runs'])


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan',type=Path,required=True)
    parser.add_argument('--max-new-runs',type=int)
    args=parser.parse_args()
    run(args.plan,args.max_new_runs)
    return 0


if __name__=='__main__':sys.exit(main())
