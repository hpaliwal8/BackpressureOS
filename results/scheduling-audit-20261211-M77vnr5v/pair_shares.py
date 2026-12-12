"""Measure the prespecified simultaneous compute intervals, trimming 50 ms at each end."""
from bisect import bisect_right
from collections import Counter
import argparse
import csv
import hashlib
import json
from pathlib import Path

out = Path(__file__).resolve().parent

def rows(p):
    with p.open() as s:
        return list(csv.DictReader(s))

def cpu_at(data,at):
    j=bisect_right([int(x['time_ns']) for x in data],at)
    a,b=data[j-1:j+1]
    fraction=(at-int(a['time_ns']))/(int(b['time_ns'])-int(a['time_ns']))
    return int(a['cpu_ns'])+fraction*(int(b['cpu_ns'])-int(a['cpu_ns']))

def trial(p, active):
    proof=json.loads((p/'integration.json').read_text())
    assert proof['passed'] and proof['kernel_cpu_charge']['verified'] and proof['kernel_counters']['event_drops']==0
    obs=rows(p/'requests.observations.csv')
    selected=[[r for r in obs if int(r['stage'])==i and r['healthy']=='1'] for i in range(3)]
    starts=[];ends=[]
    for stage in range(active):
        job=active-stage
        events=rows(p/f'requests.stage-{stage}.csv')
        starts.append(int(next(r['observed_ns'] for r in events if int(r['id'])==job)))
        ends.append(int(next(r['last_sample_ns'] for r in selected[stage] if int(r['count'])==job+1)))
    lo=max(starts)+50_000_000
    hi=min(ends)-50_000_000
    assert hi>lo
    r=[{k:int(v) for k,v in row.items()} for row in rows(p/'kernel.csv')]
    kernel=[e for e in r if e['start_ns']>=lo and e['stop_ns']<=hi]
    assert {e['stage'] for e in kernel}==set(range(active))
    expected=proof['static_weights_on_qualified_ticks']
    controls={int(r['epoch']):r for r in rows(p/'weights.csv')}
    assert all(e['reason']==0 for e in kernel)
    fallback=[e for e in kernel if e['effective_weight']!=expected[e['stage']]]
    if active==2: assert not fallback
    else: assert all(controls[e['epoch']]['health']!='healthy' and e['effective_weight']==1000 for e in fallback)
    cpu=[sum(e['exec_stop_ns']-e['exec_start_ns'] for e in kernel if e['stage']==i) for i in range(active)]
    obs_cpu=[cpu_at(rr,hi)-cpu_at(rr,lo) for rr in selected]
    for i in range(active):
        mid=[r for r in selected[i] if lo<=int(r['time_ns'])<=hi]
        assert len(mid)>5 and all(r['held']=='1' and r['worker_state']=='2' and r['os_state']==str(ord('R')) for r in mid)
    if active==2: assert all(r['held']=='0' and r['worker_state']=='1' for r in selected[2] if lo<=int(r['time_ns'])<=hi)
    assert kernel == sorted(kernel, key=lambda e: e['start_ns'])
    assert all(e['runnable'] for e in kernel)
    return {'expected_vector':expected,'earliest_end_ns':min(ends),'latest_start_ns':max(starts),
            'window_s':(hi-lo)/1e9, 'worker_cpu_ns':cpu,'events':len(kernel),
            'fallback_events_with_different_weight':len(fallback),
            'fallback_cpu_fraction':sum(e['exec_stop_ns']-e['exec_start_ns'] for e in fallback)/sum(cpu),
            'stage_changes_between_runs':sum(a['stage']!=b['stage'] for a,b in zip(kernel,kernel[1:])),
            'by_stage_executions':dict(Counter(e['stage'] for e in kernel)),
            'kernel_A_share_percent':100*cpu[0]/sum(cpu),'kernel_service_window_fraction':sum(cpu)/(hi-lo),
            'observer_A_share_percent':100*obs_cpu[0]/sum(obs_cpu[:active]),
            'kernel_service_share_percent':[100*x/sum(cpu) for x in cpu],
            'observer_service_share_percent':[100*x/sum(obs_cpu[:active]) for x in obs_cpu[:active]],
            'A_expected_percent':100*expected[0]/sum(expected[:active]),
            'cleanup':json.loads((p/'verification.json').read_text())['cleanup_passed'],
            'sha256':proof['input_sha256']}

parser=argparse.ArgumentParser(description=__doc__)
parser.add_argument('--three', action='store_true')
three=parser.parse_args().three
results={tag:trial(out/tag,3 if three else 2) for tag in (('three-favor-a','three-favor-b') if three else ('favor-a','favor-b','equal'))}
print(json.dumps(results,indent=2))
