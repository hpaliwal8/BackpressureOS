"""Find in-run slice refills and conservative evidence of competing runnable workers."""
import csv, json
from bisect import bisect_left,bisect_right
from pathlib import Path
import hashlib
out=Path(__file__).resolve().parent
base=out.parent/'evaluation-fixes-20261211-ogFQkz2k'

def rows(path):
    with path.open() as f:
        return list(csv.DictReader(f))

def check(p):
    proof=json.loads((p/'integration.json').read_text()); lo,hi=proof['observer']['interval_ns']
    assert proof['full_integration_verified'] and proof['kernel_cpu_charge']['verified']
    obs=rows(p/'requests.observations.csv')
    obs=[(int(x['time_ns']),int(x['time_ns'])+int(x['observation_duration_ns']),int(x['stage'])) for x in obs if x['healthy']=='1' and x['os_state']==str(ord('R')) and x['worker_state']!='4']
    ot=[x[0] for x in obs]
    controls=rows(p/'weights.csv'); healthy={int(x['epoch']) for x in controls if x['health']=='healthy'}
    events=[{k:int(v) for k,v in row.items()} for row in rows(p/'kernel.csv')]
    work=[e for e in events if e['epoch'] in healthy and lo<=e['start_ns']<=e['stop_ns']<=hi and e['reason']==0]
    custom=[e for e in work if e['custom_enqueue'] and e['slice_ns']==1000000]
    refill=[e for e in custom if e['remaining_slice_ns']>e['slice_ns']]
    seen=[]
    for e in refill:
        start,stop=e['start_ns'],e['stop_ns']
        matches=[(end,s) for begin,end,s in obs[bisect_left(ot,start):bisect_right(ot,stop)]
                 if s!=e['stage'] and end<=stop]
        if matches:
            first,other=min(matches)
            seen.append(dict(wait_lower_bound_ns=stop-first,stage=e['stage'],other_stage=other,start_ns=start,stop_ns=stop,
                             slice_ns=e['slice_ns'],remaining_slice_ns=e['remaining_slice_ns'],cpu_service_ns=e['exec_stop_ns']-e['exec_start_ns']))
    return dict(healthy_events=len(work),start_with_custom_1ms=len(custom),ending_with_more_than_1ms=len(refill),
                refilled_runs_with_other_R_sampled=len(seen),
                longest_seen=sorted(seen,key=lambda x:-x['wait_lower_bound_ns'])[:3],
                inputs=proof['input_sha256'])

print(json.dumps({p:check(base/p) for p in ('full-arm64-105','full-105')},indent=2))
