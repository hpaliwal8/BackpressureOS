"""Run two scheduling-evidence integrity probes on temporary copies of genuine traces."""
import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path
import sys
import tempfile

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
FINAL = OUT.parent/'solo-dispatch-fixes-20261211-ovGmoP60/final'
sys.path.insert(0,str(ROOT/'scripts'))
from analyze_integration import analyze_run
from analyze_weight_step import analyze_trial

MASK = (1 << 64)-1

def rows(path):
    with path.open(newline='') as f:
        return list(csv.DictReader(f))

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def debt_regressions(events):
    previous, physical, backwards = {}, 0, 0
    worst = 0
    for e in events:
        tid, base = e['tid'],int(e['resume_vtime_before'])
        last = previous.get(tid)
        if last and last['renewed']=='0':
            physical += 1
            delta = (base-int(last['vtime_after'])) & MASK
            if delta >= 1<<63:
                backwards += 1
                worst = max(worst, (1<<64)-delta)
        previous[tid] = e
    return {'between_physical_runs':physical, 'backwards':backwards,'max_backward_vtime_ns':worst}

def reset_debt(events):
    # Preserve both per-grant equations, all true CPU clocks and every continuous renewal.
    # Subtract the wakeup/entry base from every event in each physical run, modulo u64.
    base = {}
    for e in events:
        tid=e['tid']
        offset=base.setdefault(tid,int(e['resume_vtime_before']))
        for key in ('resume_vtime_before','vtime_before','vtime_after'):
            e[key]=str((int(e[key])-offset)&MASK)
        if e['renewed']=='0':
            del base[tid]
    assert not base

def zero_service(events):
    stage = [e for e in events if e['stage']=='2']
    constant=stage[0]['exec_start_ns']
    for e in stage:
        e.update(exec_start_ns=constant,exec_stop_ns=constant,resume_cpu_ns='0',
                 resume_vtime_before='0',vtime_before='0',vtime_after='0')

def service_c(events):
    return sum(int(e['exec_stop_ns'])-int(e['exec_start_ns'])+int(e['resume_cpu_ns'])
               for e in events if e['stage']=='2')

def pipeline(path):
    r=analyze_run(path)
    return {k:r[k] for k in ('passed','full_integration_verified','kernel_cpu_charge','issues')}

def allocation(path):
    r=analyze_trial(path,'competition',1,require_cpu_charge=True,bounded_slices=True,
                    require_renewals=True,require_resume=True)
    return {k:r[k] for k in ('passed','violations','kernel_cpu_charge')}

def probe(path, mutate, analyze, save_to=None):
    events=rows(path/'kernel.csv')
    result={'source':str(path.relative_to(ROOT)), 'original_sha256':digest(path/'kernel.csv'),
            'original_gate':analyze(path),'original_clock_service_c_ns':service_c(events),
            'original_vtime':debt_regressions(events)}
    assert result['original_gate']['passed'] and result['original_vtime']['backwards'] == 0
    if (path/'cpu_samples.csv').exists():
        samples=[int(r['cpu_ns']) for r in rows(path/'cpu_samples.csv') if r['stage']=='2']
        result['untouched_stage_c_clock_gain_ns']=samples[-1]-samples[0]
        result['cpu_samples_sha256']=digest(path/'cpu_samples.csv')
    mutate(events)
    with tempfile.TemporaryDirectory() as temp:
        stage=Path(temp)
        for f in path.iterdir():
            if f.name!='kernel.csv':
                (stage/f.name).symlink_to(f)
        with (stage/'kernel.csv').open('x', newline='') as f:
            writer=csv.DictWriter(f,fieldnames=events[0].keys())
            writer.writeheader()
            writer.writerows(events)
        result.update(altered_sha256=digest(stage/'kernel.csv'), altered_vtime=debt_regressions(events),
                      altered_clock_service_c_ns=service_c(events), altered_gate=analyze(stage))
        if save_to:
            with save_to.open('xb') as stream:
                stream.write(gzip.compress((stage/'kernel.csv').read_bytes(), compresslevel=6, mtime=0))
    assert digest(path/'kernel.csv') == result['original_sha256']
    return result

if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--save-altered', type=Path, help='New directory for the two altered kernel CSVs as gzip files')
    dest = parser.parse_args().save_altered
    if dest is not None:
        dest.mkdir()
    print(json.dumps({
        'reset_between_physical_runs':probe(FINAL/'full-105',reset_debt,pipeline,
            dest/'reset-debt.kernel.csv.gz' if dest else None),
        'missing_stage_c_probe_charge':probe(FINAL/'competition-repeat/trial-01',zero_service,allocation,
            dest/'zero-c-service.kernel.csv.gz' if dest else None)
    },indent=2))
