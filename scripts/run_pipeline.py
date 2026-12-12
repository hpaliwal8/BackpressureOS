#!/usr/bin/env python3
"""Finite manifest-based integration run; never replaces an active scheduler.

Root is required for bpos/nice and kernel attachment. Linux
runs are also useful for unprivileged correctness checks.
"""
import argparse
import ctypes
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import traceback

from analyze_pipeline import analyze
from workload_manifest import load_manifest
from weight_step import capture_source, state, validation_lock, PINS

ROOT = Path(__file__).resolve().parent.parent
SCHEDSTATS = Path('/proc/sys/kernel/sched_schedstats')
SHARED_MEMORY = Path('/dev/shm')
MODES = ('linux','equal','static','cost','frozen','full','nice')


def save(path,value):
    path.write_text(json.dumps(value,indent=2,allow_nan=False)+'\n')


def program_stats():
    return json.loads(subprocess.check_output(['bpftool','-j','prog','show'],text=True))


def enable_runtime_stats():
    # Local Linux uapi: BPF_ENABLE_STATS=32, attr.enable_stats.type=0
    # (BPF_STATS_RUN_TIME). This reference-counted enable ends when fd closes;
    # no persistent sysctl is modified. Profiling changes overhead, so is opt-in.
    syscall_nr={'aarch64':280,'x86_64':321}.get(os.uname().machine)
    if syscall_nr is None:raise RuntimeError('unsupported bpf syscall architecture')
    libc=ctypes.CDLL(None,use_errno=True)
    libc.syscall.restype=ctypes.c_long
    attr=ctypes.c_uint32(0)
    fd=libc.syscall(ctypes.c_long(syscall_nr),ctypes.c_int(32),ctypes.byref(attr),ctypes.c_uint32(4))
    if fd<0:raise OSError(ctypes.get_errno(),'BPF_ENABLE_STATS')
    return fd


def stop(proc):
    forced=False
    if proc is not None and proc.poll() is None:
        proc.send_signal(signal.SIGINT)
        try: proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            forced=True
            proc.kill()
            proc.wait(timeout=3)
    return forced


def run(args):
    out=args.output.resolve()
    created_parents=[]
    parent=out.parent
    while not parent.exists():
        created_parents.append(parent)
        parent=parent.parent
    out.mkdir(parents=True,exist_ok=False)
    if 'SUDO_UID' in os.environ:
        for parent in created_parents:
            os.chown(parent,int(os.environ['SUDO_UID']),int(os.environ['SUDO_GID']))
    report={'passed':False,'mode':args.mode,'error':None,'commands':[], 'measurement_revision':5,
            'started_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
            'before':state(),'schedstats_before':SCHEDSTATS.read_text().strip(),
            'proc_stat_before':Path('/proc/stat').read_text()}
    loader=benchmark=controller=None
    stats_fd=None
    old_program_ids=set()
    telemetry_directory=None
    logs=[]
    try:
        capture_source(out)
        binary_paths=['target/release/bpos-benchmark','target/release/bpos-controller',
                      'crates/bpos-loader/target/release/bpos-loader','bpf/build/scx_bpos.bpf.o']
        save(out/'binary-sha256.json',{f:hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in binary_paths})
        # Copy exact bytes and optional metadata before touching the scheduler.
        manifest=args.manifest.resolve()
        load_manifest(manifest)
        data=manifest.read_bytes()
        (out/'manifest.csv').write_bytes(data)
        metadata=manifest.with_suffix('.json')
        if metadata.exists(): (out/'manifest.json').write_bytes(metadata.read_bytes())
        report['manifest_sha256']=hashlib.sha256(data).hexdigest()
        report['configuration']=vars(args).copy()
        report['configuration']={k:str(v) if isinstance(v,Path) else v for k,v in report['configuration'].items()}
        if state()['state']!='disabled': raise RuntimeError('existing scheduler; leave it untouched')
        use_bpos=args.mode not in ('linux','nice')
        if os.geteuid()==0 and any(p.exists() for p in PINS): raise RuntimeError('existing project pins; investigate owner')
        if (use_bpos or args.mode=='nice') and os.geteuid()!=0:
            raise PermissionError('this configuration requires root')
        if args.profile_bpf:
            if not use_bpos:raise ValueError('--profile-bpf requires a bpos mode')
            old_program_ids={p['id'] for p in program_stats()}
            stats_fd=enable_runtime_stats()
        report['schedstats_during']=SCHEDSTATS.read_text().strip()
        os.sched_setaffinity(0,{args.control_cpu})
        # Own the directory before a child can create the telemetry file.
        telemetry_directory = tempfile.TemporaryDirectory(prefix='bpos-', dir=SHARED_MEMORY)
        telemetry = Path(telemetry_directory.name)/'telemetry'
        def launch(argv,name):
            log=(out/f'{name}.log').open('w');logs.append(log)
            report['commands'].append(argv)
            save(out/'verification.json',report)
            return subprocess.Popen(argv,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        if use_bpos:
            cmd=[str(ROOT/'crates/bpos-loader/target/release/bpos-loader'),str(ROOT/'bpf/build/scx_bpos.bpf.o')]
            if args.diagnostics:cmd+=['--events',str(out/'kernel.csv')]
            loader=launch(cmd,'loader')
            deadline=time.monotonic()+8
            while state()!={'state':'enabled','ops':'bpos'}:
                if loader.poll() is not None or time.monotonic()>deadline:raise RuntimeError('loader failed to attach')
                time.sleep(.05)
            if stats_fd is not None:
                save(out/'bpf-stats-start.json',[p for p in program_stats() if p['id'] not in old_program_ids])
        backend='bpos' if use_bpos else ('nice' if args.mode=='nice' else 'dry')
        policy='full' if args.mode in ('linux','nice') else args.mode
        control_cmd=[str(ROOT/'target/release/bpos-controller'),'--telemetry',str(telemetry),
                     '--csv',str(out/'weights.csv'),'--mode',policy,'--backend',backend,
                     '--control-cpu',str(args.control_cpu),'--interval-ms','20','--observation-ttl-ms','250',
                     '--max-seconds',str(args.timeout+5),'--static',args.static,'--frozen',args.frozen]
        controller=launch(control_cmd,'controller')
        command=[str(ROOT/'target/release/bpos-benchmark'),'--manifest',str(out/'manifest.csv'),
                 '--csv',str(out/'requests.csv'),'--telemetry',str(telemetry),'--capacity',str(args.capacity),
                 '--worker-cpus',str(args.worker_cpu),'--generator-cpu',str(args.control_cpu),
                 '--delay-ms','1500','--require-controller']
        if use_bpos:command+=['--sched-ext']
        if getattr(args,'observer_read_under_lock',False):command.append('--observer-read-under-lock')
        benchmark=launch(command,'benchmark')
        deadline=time.monotonic()+args.timeout
        fault_deadline=time.monotonic()+args.kill_controller_after_ms/1000 if args.kill_controller_after_ms else None
        with (out/'state.jsonl').open('w') as states:
            while benchmark.poll() is None:
                status=state()
                states.write(json.dumps({'mono_ns':time.monotonic_ns(),**status})+'\n');states.flush()
                if fault_deadline is not None and time.monotonic()>=fault_deadline:
                    report['intentional_controller_kill_ns']=time.monotonic_ns()
                    controller.kill()
                    fault_deadline=None
                if use_bpos and (status!={'state':'enabled','ops':'bpos'} or loader.poll() is not None):
                    raise RuntimeError('scheduler detached during workload')
                if not use_bpos and status['state']!='disabled':
                    raise RuntimeError('unexpected scheduler enabled during Linux workload')
                if controller.poll() is not None:
                    # Normal terminal acknowledgement may precede benchmark exit.
                    text=(out/'controller.log').read_text()
                    if controller.returncode!=0 or 'health=terminal' not in text:
                        raise RuntimeError('controller exited before verified terminal observation; abort workers')
                if time.monotonic()>deadline:raise TimeoutError('pipeline timeout')
                time.sleep(.05)
        report['observation_end_ns']=time.monotonic_ns()
        if benchmark.returncode:raise RuntimeError(f'benchmark exited {benchmark.returncode}')
        try:controller.wait(timeout=3)
        except subprocess.TimeoutExpired:raise RuntimeError('controller missed terminal snapshot')
        if controller.returncode:raise RuntimeError(f'controller exited {controller.returncode}')
        report['during']=state()
    except BaseException as e:
        report['error']=f'{type(e).__name__}: {e}'
        report['observation_end_ns']=time.monotonic_ns()
        (out/'failure.txt').write_text(traceback.format_exc())
    finally:
        # Stop source first on errors: nice weights cannot persist on living orphan workers.
        signal.signal(signal.SIGINT,signal.SIG_IGN)
        signal.signal(signal.SIGTERM,signal.SIG_IGN)
        report['cleanup_errors']=[]
        if stats_fd is not None:
            try:save(out/'bpf-stats-end.json',[p for p in program_stats() if p['id'] not in old_program_ids])
            except Exception as e:report['cleanup_errors'].append(f'BPF stats snapshot: {e}')
        for name,proc in [('benchmark',benchmark),('controller',controller),('loader',loader)]:
            try:report['forced_'+name+'_kill']=stop(proc)
            except BaseException as e:report['cleanup_errors'].append(f'{name}: {e}')
            report[name+'_exit']=proc.returncode if proc else None
        if stats_fd is not None:os.close(stats_fd)
        if telemetry_directory is not None:
            try:
                telemetry_directory.cleanup()
            except OSError as error:
                report['cleanup_errors'].append(f'telemetry: {error}')
        report['schedstats_after']=SCHEDSTATS.read_text().strip()
        report['after']=state()
        report['proc_stat_after']=Path('/proc/stat').read_text()
        report['remaining_pins']=[str(p) for p in PINS if p.exists()] if os.geteuid()==0 else None
        report['cleanup_passed']=(report['after']['state']=='disabled' and not report['remaining_pins']
                                  and report['schedstats_after']==report['schedstats_before']
                                  and not report['cleanup_errors']
                                  and all(not report.get('forced_'+n+'_kill',True) for n in ('benchmark','controller','loader'))
                                  and all(p is None or p.returncode==0 for p in (benchmark,controller,loader)))
        for log in logs:log.close()
        save(out/'verification.json',report)
    try:
        analysis=analyze(out/'manifest.csv',out/'requests.arrivals.csv',out/'requests.completions.csv',
                         observation_end_ns=report['observation_end_ns'],expected_manifest_sha256=report.get('manifest_sha256'),
                         require_admissions=True, require_completion_evidence=True)
        save(out/'analysis.json',analysis)
        report['passed']=report['error'] is None and report['cleanup_passed'] and analysis['status']=='complete'
    except Exception as e:
        report['analysis_error']=str(e)
    save(out/'verification.json',report)
    if 'SUDO_UID' in os.environ:
        for path in [*out.rglob('*'),out]:os.chown(path,int(os.environ['SUDO_UID']),int(os.environ['SUDO_GID']),follow_symlinks=False)
    print(json.dumps({'output':str(out),'passed':report['passed'],'error':report['error'],'cleanup':report['cleanup_passed']}),flush=True)
    return report


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--manifest',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--mode',choices=MODES,required=True)
    p.add_argument('--capacity',type=int,default=8)
    p.add_argument('--worker-cpu',type=int,default=1)
    p.add_argument('--control-cpu',type=int,default=0)
    p.add_argument('--timeout',type=int,default=90)
    p.add_argument('--static',default='1000,1000,1000')
    p.add_argument('--frozen',default='1,1,1.5')
    p.add_argument('--diagnostics',action='store_true')
    p.add_argument('--observer-read-under-lock',action='store_true',
                   help='control condition: keep the pipeline mutex across observer /proc reads')
    p.add_argument('--profile-bpf',action='store_true',help='temporary fd-scoped BPF runtime counters; separate overhead trial')
    p.add_argument('--kill-controller-after-ms',type=int,default=0,help='finite watchdog fault test; intentionally fails performance receipt')
    args=p.parse_args()
    if args.timeout<1 or args.timeout>600 or args.capacity<1:p.error('timeout1..600, capacity positive')
    if args.kill_controller_after_ms<0:p.error('fault delay must be nonnegative')
    if args.worker_cpu==args.control_cpu or not {args.worker_cpu,args.control_cpu}<=os.sched_getaffinity(0):p.error('two distinct available CPUs required')
    def interrupted(signum,frame):raise KeyboardInterrupt(f'signal {signum}')
    signal.signal(signal.SIGTERM,interrupted)
    with validation_lock(attach=os.geteuid()==0):
        return 0 if run(args)['passed'] else 1


if __name__=='__main__':sys.exit(main())
