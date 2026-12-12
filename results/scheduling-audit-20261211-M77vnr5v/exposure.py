"""Check which adaptive weights the archived stage snapshots actually accompanied."""
import csv,json
from collections import Counter, defaultdict
from pathlib import Path

out=Path(__file__).resolve().parent
archive=out.parent/'vm-reevaluation-20261210-RpyVrITt/evaluation/runs'
totals=defaultdict(Counter)
for path in sorted(archive.glob('b*-*-full')):
    regime=path.name.split('-')[1]
    proof=json.loads((path/'integration.json').read_text())
    lo,hi=proof['observer']['interval_ns']
    windows=[(t['start_ns'],t['end_ns']) for t in proof['completion']['primary']['transitions']]
    ready=defaultdict(list)
    with (path/'requests.observations.csv').open() as f:
        for r in csv.DictReader(f):
            if r['healthy']=='1' and r['os_state']==str(ord('R')) and r['worker_state']!='4':
                ready[int(r['time_ns'])].append(int(r['stage']))
    with (path/'weights.csv').open() as f:
        for r in csv.DictReader(f):
            at=int(r['update_begin_ns'])
            if r['health']!='healthy' or not lo<=at<=hi:
                continue
            group=ready[int(r['observed_mono_ns'])]
            w=[int(r['weight_'+k]) for k in 'abc']
            for scope in (['work','score_windows'] if any(a<=at<b for a,b in windows) else ['work']):
                stat=totals[regime+'/'+scope]
                stat['eligible_ticks']+=1
                if len(group)==2:
                    stat['two_runnable']+=1
                    if 100*max(w[i] for i in group)>=55*sum(w[i] for i in group):
                        stat['two_request_at_least_55_percent_of_active_pair']+=1
                if len(group)==3:
                    stat['three_runnable']+=1
                    if max(w)>1500: stat['three_request_over_half']+=1
print(json.dumps(totals,indent=2))
