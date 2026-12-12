"""Compare the primary journal with the final request table and stage-C FIFO counters."""
import argparse
import csv
import os
import hashlib
import json
from pathlib import Path
import sys
import tempfile

out=Path(__file__).resolve().parent
repo=out.parents[1]
sys.path.insert(0,str(repo/'scripts'))
from analyze_integration import analyze_run

def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))

def checks(path):
    jobs=read(path/'requests.completions.csv')
    ends={int(r['id']):int(r['finished_ns']) for r in jobs}
    obs=read(path/'requests.observations.csv')
    samples={(int(r['count'])-1,int(r['last_sample_ns'])) for r in obs if r['stage']=='2' and int(r['count'])>0}
    final=read(path/'requests.csv')
    return dict(jobs=len(ends), sampled_completions=len(samples),
                sampled_mismatches=sum(ends.get(i)!=when for i,when in samples),
                final_mismatches=sum(ends.get(int(r['id']))!=int(r['finished_ns']) for r in final)+len(ends.keys()-{int(r['id']) for r in final}),
                end_count_mismatches=sum(int(r['count'])!=len(ends) for r in obs[-3:]),
                unordered_completions=sum(ends[i]<ends[i-1] for i in range(1,len(ends))))

def fault():
    source=repo/'results/evaluation-fixes-20261211-ogFQkz2k/full-arm64-105'
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp)
        for f in source.iterdir():
            if f.name!='requests.completions.csv':
                (p/f.name).symlink_to(f)
        leaders={int(r['id']) for r in read(source/'requests.stage-2.csv')}
        rows=read(source/'requests.completions.csv')
        admissions={int(r['id']):int(r['admitted_ns']) for r in read(source/'requests.admissions.csv')}
        prev=0
        for row in rows:
            i=int(row['id'])
            # Keep phase-leader timings intact and preserve FIFO chronology.
            prev=max(prev+1,int(row['finished_ns']) if i in leaders else admissions[i])
            row['finished_ns']=prev
        with (p/'requests.completions.csv').open('x') as f:
            writer=csv.DictWriter(f,fieldnames=['id','finished_ns'])
            writer.writeheader();writer.writerows(rows)
        forged=analyze_run(p)
        original=analyze_run(source)
        key='mean_transition_area_request_ms'
        return dict(source=str(source.relative_to(repo)), genuine_score=original['completion']['primary'][key],
                    altered_score=forged['completion']['primary'][key],verified=forged['full_integration_verified'],
                    validation_issues=forged['issues'],crosscheck=checks(p),
                    altered_journal_sha256=hashlib.sha256((p/'requests.completions.csv').read_bytes()).hexdigest())

def main():
    sets=[('december',repo/'results/vm-reevaluation-20261210-RpyVrITt/evaluation/runs'),
          ('observer',repo/'results/observer-lock-20261211-NjdYWwrd/campaign/runs')]
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--write-runs',type=Path,help='optional fresh path for the per-run CSV')
    args=parser.parse_args()
    summary={}
    with (args.write_runs.open('x',newline='') if args.write_runs else open(os.devnull,'w')) as f:
        writer=None
        for name,base in sets:
            totals={}
            occupancy={}
            for path in sorted(base.iterdir()):
                if not path.is_dir(): continue
                checked=checks(path)
                for k,v in checked.items():
                    totals[k]=totals.get(k,0)+v
                totals['runs']=totals.get('runs',0)+1
                if name=='december' and path.name.endswith('-full'):
                    regime=path.name.split('-')[1]
                    d=json.loads((path/'integration.json').read_text())['observer']['sampled_runnable_count_dwell_ns']
                    times=occupancy.setdefault(regime,[0]*4)
                    for i in range(4):
                        times[i]+=d.get(str(i),0)
                row={'study':name,'run':path.name,**checked}
                if writer is None:
                    writer=csv.DictWriter(f,fieldnames=list(row));writer.writeheader()
                writer.writerow(row)
            summary[name]=dict(totals=totals,full_runnable_dwell_by_regime_ns=occupancy)
    summary['pre_checkpoint_fault']=fault()
    print(json.dumps(summary,indent=2))

if __name__=='__main__':main()
