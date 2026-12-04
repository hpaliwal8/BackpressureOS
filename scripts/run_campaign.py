#!/usr/bin/env python3
"""Execute a frozen, randomized plan serially through the finite pipeline runner.

This process is unprivileged. For privileged trials, run from a terminal using
ordinary sudo authentication for the finite runner.
Plans and every attempted run are retained; a failed attempt stops the campaign.
Resume skips existing successful receipts and never overwrites an attempt.
Between trials, fsync evidence before atomically publishing progress. This adds
inter-run I/O/spacing, outside measured workloads; it cannot guarantee host-disk
durability if the VM/storage stack does not honor fsync.
"""
import argparse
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

ROOT = Path(__file__).resolve().parent.parent
BINARY_PATHS = ('target/release/bpos-benchmark','target/release/bpos-controller',
                'crates/bpos-loader/target/release/bpos-loader','bpf/build/scx_bpos.bpf.o')
DURABILITY = 'fsync-evidence-before-atomic-status-v1; between-run I/O only'
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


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


def checkpoint_attempt(out,directory):
    """A failed flush propagates: no success status and no next workload."""
    begin=time.monotonic_ns()
    if out.exists() or out.is_symlink():
        sync_tree(out)
        sync_directory(out.parent)  # persist the run-directory entry too
    log=directory/'execution.jsonl'
    if log.exists() or log.is_symlink():sync_file(log)
    return time.monotonic_ns()-begin


def run(plan_path, limit=None):
    plan_path=plan_path.resolve()
    directory=plan_path.parent
    plan_digest=digest(plan_path)
    if (directory/'plan.sha256').read_text().split()[0]!=plan_digest:
        raise ValueError('plan differs from its frozen SHA256')
    plan=json.loads(plan_path.read_text())
    if not plan.get('frozen_before_execution'):
        raise ValueError('plan must be explicitly frozen before execution')
    expected=plan['binary_sha256']
    source_expected=plan['runner_source_sha256']
    for p,h in source_expected.items():
        if digest(ROOT/p)!=h:raise ValueError(f'runner source changed after freeze: {p}')
    if set(expected)!=set(BINARY_PATHS):raise ValueError('freeze must include all four binaries')
    ids=[s['id'] for s in plan['runs']]
    if len(set(ids))!=len(ids) or any(not re.fullmatch(r'[A-Za-z0-9_-]+',s) for s in ids):
        raise ValueError('run IDs must be unique safe directory names')
    if any(digest(ROOT/p)!=h for p,h in expected.items()):
        raise ValueError('binary changed after plan freeze; preserve plan and investigate')
    # Flush plan, manifests, original/source-plan provenance and their directory
    # entries before any workload. Existing attempts are checkpointed on resume.
    sync_tree(directory,exclude=('runs',))
    sync_directory(directory.parent)
    os.sched_setaffinity(0,{plan['configuration']['control_cpu']})
    attempted=0
    records=[]
    for spec in plan['runs']:
        if digest(plan_path)!=plan_digest:raise ValueError('plan changed during execution')
        if any(digest(ROOT/p)!=h for p,h in source_expected.items()):
            raise ValueError('runner source changed during campaign')
        manifest=(directory/spec['manifest']).resolve()
        if not manifest.is_relative_to(directory) or digest(manifest)!=spec['manifest_sha256']:
            raise ValueError('invalid or changed frozen manifest')
        out=directory/'runs'/spec['id']
        receipt=out/'verification.json'
        integration=out/'integration.json'
        if out.exists():
            if not(receipt.exists() and integration.exists()):
                raise RuntimeError(f'partial existing attempt preserved: {out}')
            result=json.loads(receipt.read_text())
            checked=json.loads(integration.read_text())
            if not result.get('passed') or not checked.get('passed'):
                raise RuntimeError(f'failed existing attempt preserved: {out}')
            config=result.get('configuration',{})
            required={k:plan['configuration'][k] for k in ('capacity','worker_cpu','control_cpu','timeout')}
            required.update({k:spec[k] for k in ('mode','static','frozen','diagnostics')})
            if result.get('manifest_sha256')!=spec['manifest_sha256'] or any(config.get(k)!=v for k,v in required.items()):
                raise ValueError(f'existing attempt differs from frozen spec: {out}')
            if json.loads((out/'binary-sha256.json').read_text())!=expected:
                raise ValueError(f'existing attempt used different binaries: {out}')
            archived_sources=json.loads((out/'source-sha256.json').read_text())
            if any(archived_sources.get(name)!=value for name,value in source_expected.items()):
                raise ValueError(f'existing attempt used different runner sources: {out}')
            # A crash can persist the integration receipt before the raw-data
            # checkpoint. Never promote that attempt using passed flags alone.
            inputs=checked.get('input_sha256')
            if not isinstance(inputs,dict) or not inputs:
                raise ValueError(f'existing attempt lacks raw input hashes: {out}')
            for name,value in inputs.items():
                relative=Path(name)
                if (relative.is_absolute() or '..' in relative.parts or
                        (out/relative).is_symlink() or digest(out/relative)!=value):
                    raise ValueError(f'existing raw evidence changed: {out/name}')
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
            print(json.dumps({'starting':spec['id'],'index':len(records)+1,'total':len(plan['runs'])}),flush=True)
            with (directory/'execution.jsonl').open('a') as log:
                log.write(json.dumps({'id':spec['id'],'command':cmd,'started_ns':time.monotonic_ns()})+'\n')
            child_cpus={plan['configuration']['control_cpu'],plan['configuration']['worker_cpu']}
            child=subprocess.Popen(cmd,cwd=ROOT,preexec_fn=lambda:os.sched_setaffinity(0,child_cpus))
            try:code=child.wait(timeout=plan['configuration']['timeout']+60)
            except BaseException:
                # sudo forwards termination to the finite runner, which owns
                # child cleanup. Preserve its receipt and then stop this plan.
                child.send_signal(signal.SIGTERM)
                try:child.wait(timeout=15)
                except subprocess.TimeoutExpired:pass
                raise
            attempted+=1
            result=json.loads(receipt.read_text()) if receipt.exists() else {'passed':False}
            try:checked=analyze_run(out)
            except Exception as e:checked={'passed':False,'error':str(e)}
            if out.exists():save(integration,checked)
            if code or not result.get('passed') or not checked.get('passed'):
                checkpoint_attempt(out,directory)
                save(directory/'campaign-status.json',{'complete':False,'failed_run':spec['id'],
                     'records':records,'plan_sha256':plan_digest,'durability':DURABILITY})
                raise RuntimeError(f'run failed; raw evidence preserved: {out}')
        if spec['diagnostics'] and not checked.get('full_integration_verified'):
            checkpoint_attempt(out,directory)
            save(directory/'campaign-status.json',{'complete':False,'failed_run':spec['id'],
                 'records':records,'plan_sha256':plan_digest,'durability':DURABILITY})
            raise RuntimeError(f'diagnostic integration gate failed: {out}')
        checkpoint_ns=checkpoint_attempt(out,directory)
        records.append({'id':spec['id'],'passed':True,'receipt_sha256':digest(receipt),
                        'integration_sha256':digest(integration),'evidence_checkpoint_ns':checkpoint_ns})
        save(directory/'campaign-status.json',{'complete':len(records)==len(plan['runs']),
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
