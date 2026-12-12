"""Finite unprivileged logging and condition-variable probes. No production binaries are replaced."""
import csv
import difflib
import gzip
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
BENCH = ROOT/'target/release/bpos-benchmark'
CONTROLLER = ROOT/'target/release/bpos-controller'
SMALL = OUT.parent/'startup-policy-recheck-20261210-LIXmESY6/bpf-full/manifest.csv'
TRACE = OUT.parent/'vm-reevaluation-20261210-RpyVrITt/evaluation/manifests/block-23-contended.csv'
sys.path.insert(0,str(ROOT/'scripts'))
from weight_step import validation_lock, state


def replace(source, before, after):
    if source.count(before) != 1: raise ValueError(f'unexpected source: {before}')
    return source.replace(before,after)


def trial(name, binary, manifest, traced=False):
    path=OUT/name
    path.mkdir()
    with tempfile.TemporaryDirectory(prefix='bpos-audit-shm-') as shared:
        shm = Path(shared)/'snapshot'
        c=[str(CONTROLLER),'--telemetry',str(shm),'--csv',str(path/'weights.csv'),'--mode','full',
           '--backend','dry','--control-cpu','0','--max-seconds','60']
        b=[str(binary),'--manifest',str(manifest),'--csv',str(path/'requests.csv'),'--telemetry',str(shm),
           '--worker-cpus','1','--generator-cpu','0','--capacity','8','--delay-ms','1500','--require-controller']
        if traced:
            prefix=['strace','-f','-qq','-yy','-s','0','-e','trace=write,writev','-o']
            b=prefix+[str(path/'benchmark.strace')]+b
            c=prefix+[str(path/'controller.strace')]+c
        (path/'commands.json').write_text(json.dumps([c,b],indent=2)+'\n')
        with (path/'benchmark.log').open('w') as bl, (path/'controller.log').open('w') as cl:
            controller=subprocess.Popen(c,stdout=cl,stderr=cl)
            try:
                subprocess.run(b,stdout=bl,stderr=bl,check=True,timeout=60)
                if controller.wait(timeout=8): raise RuntimeError('dry controller failed')
            finally:
                if controller.poll() is None:
                    controller.terminate()
                    controller.wait(timeout=10)
    if traced:
        results={}
        for program,filename in [('benchmark','requests.observations.csv'),('controller','weights.csv')]:
            log=path/(program+'.strace')
            text=log.read_text()
            lines=[s for s in text.splitlines() if 'write' in s and str(path/filename)+'>' in s]
            with (path/filename).open() as stream:
                n=sum(1 for _ in csv.DictReader(stream))
            results[filename]={'rows_excluding_header':n,'write_calls_including_header':len(lines)}
            with log.open('rb') as src, gzip.open(str(log)+'.gz','wb') as dest:
                shutil.copyfileobj(src,dest)
            log.unlink()
        print(results,flush=True)
        (path/'writes.json').write_text(json.dumps(results,indent=2)+'\n')


def wakes():
    file=ROOT/'crates/bpos-benchmark/src/main.rs'
    initial=file.read_text()
    src=replace(initial,'struct Pipeline {','''static POP_WAITS: [AtomicU64;3] = [const { AtomicU64::new(0) }; 3];
static EMPTY_WAKE: [AtomicU64;3] = [const { AtomicU64::new(0) }; 3];
struct Pipeline {''')
    src=replace(src,'s = self.changed.wait(s).unwrap();','''s = self.changed.wait(s).unwrap();
            POP_WAITS[stage].fetch_add(1, Ordering::Relaxed);
            if s.queues[stage].is_empty() && !s.closed[stage] {
                EMPTY_WAKE[stage].fetch_add(1, Ordering::Relaxed);
            }''')
    src=replace(src,'    let ack_timeout_ms =', '''    eprintln!("input_wait_returns={:?} empty_open_returns={:?}", POP_WAITS.each_ref().map(|a|a.load(Ordering::Relaxed)), EMPTY_WAKE.each_ref().map(|a|a.load(Ordering::Relaxed)));
    let ack_timeout_ms =''')
    separate=replace(src,'    changed: Condvar,','    data_ready: [Condvar;3],\n    space_ready: [Condvar;3],')
    separate=replace(separate,'        changed: Condvar::new(),',
                     '        data_ready: std::array::from_fn(|_| Condvar::new()),\n        space_ready: std::array::from_fn(|_| Condvar::new()),')
    separate=replace(separate,'.changed\n                .wait(s)', '.space_ready[stage]\n                .wait(s)')
    separate=replace(separate,'self.changed.wait(s).unwrap()', 'self.data_ready[stage].wait(s).unwrap()')
    separate=replace(separate,'self.changed.notify_all();\n        Ok(())','self.data_ready[stage].notify_one();\n        Ok(())')
    separate=replace(separate,'self.changed.notify_all();\n        Some(job)','self.space_ready[stage].notify_one();\n        Some(job)')
    separate=replace(separate,'self.changed.notify_all();','self.space_ready[stage].notify_all();\n        self.data_ready[stage].notify_all();')
    with tempfile.TemporaryDirectory(prefix='bpos-audit-build-') as tmp:
        tmp=Path(tmp)
        ipc=tmp/'libbpos_ipc.rlib'
        subprocess.run(['rustc','--edition=2021','--crate-type=rlib','--crate-name','bpos_ipc','-C','opt-level=3',
                        str(ROOT/'crates/bpos-ipc/src/lib.rs'),'-o',str(ipc)],check=True)
        for name,source in [('broadcast',src),('targeted',separate)]:
            patch=difflib.unified_diff(initial.splitlines(True),source.splitlines(True),'benchmark.rs',name+'.rs')
            (OUT/(name+'.diff')).write_text(''.join(patch))
            rust=tmp/(name+'.rs')
            rust.write_text(source)
            binary=tmp/name
            subprocess.run(['rustc','--edition=2021','-C','opt-level=3',str(rust),
                            '--extern',f'bpos_ipc={ipc}','-o',str(binary)],check=True)
            trial(name,binary,TRACE)
            print(name,[s for s in (OUT/name/'benchmark.log').read_text().splitlines() if s.startswith('input_wait_returns')],flush=True)


if __name__=='__main__':
    os.sched_setaffinity(0,{0,1,4})
    with validation_lock():
        if state()['state']!='disabled': raise RuntimeError('another scheduler is active')
        if sys.argv[1]=='wakes': wakes()
        elif sys.argv[1]=='writes': trial('writes',BENCH,SMALL,traced=True)
        else: raise ValueError('specify wakes or writes')
