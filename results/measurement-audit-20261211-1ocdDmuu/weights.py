"""Independent bounded replay of each healthy controller output from producer counters."""
import csv
import json
import math
from pathlib import Path
import re
import shutil
import statistics
import sys
import tempfile

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from analyze_integration import analyze_run
from replay import CAMPAIGNS


def blend(old, target, last, now):
    # The exact estimator clock is between tick start and backend entry.
    a0 = math.exp(-max(0, now[1]-last[0])/1e8)
    a1 = math.exp(-max(0, now[0]-last[1])/1e8)
    return (min(a*old[0]+(1-a)*target[0] for a in (a0,a1)),
            max(a*old[1]+(1-a)*target[1] for a in (a0,a1)))


def check(path, spec, capacity):
    equal = [(1/3,1/3)]*3
    weights = equal
    previous = None
    last_tick = None
    cost = [None]*3
    cost_clock = [None]*3
    with (path/'requests.observations.csv').open() as stream:
        frames = {}
        for r in csv.DictReader(stream):
            key = (int(r['run_id']),int(r['time_ns']))
            frames.setdefault(key,[None]*3)[int(r['stage'])] = (int(r['count']),int(r['compute_cpu_ns']),
                                                                int(r['queued'])+int(r['held']))
    frozen = list(map(float,spec['frozen'].split(',')))
    mode = spec['mode']
    widths = []
    failures = []
    ticks = 0
    observed = set()
    with (path/'weights.csv').open() as stream:
        for row in csv.DictReader(stream):
            health = row['health']
            calc = (int(row['tick_start_ns']),int(row['update_begin_ns']))
            if health in ('generation_reset','counter_reset','cold_start','healthy'):
                frame=frames[int(row['run_id']),int(row['observed_mono_ns'])]
                if health in ('generation_reset','counter_reset'):
                    cost, cost_clock = [None]*3, [None]*3
                else:
                    for i, (n,c,_) in enumerate(frame):
                        n0,c0,_ = previous[i]
                        if n>n0:
                            avg=(c-c0)/(n-n0)
                            if 100<=avg<=60_000_000_000:
                                cost[i] = ((avg,avg) if cost[i] is None else
                                           blend(cost[i],(avg,avg),cost_clock[i],calc))
                                cost_clock[i] = calc
                previous = frame
            if health!='healthy':
                weights = equal
                reset = int(row.get('map_publish_begin_ns') or row['update_begin_ns'])
                last_tick = (reset,reset)
                continue
            ticks += 1
            q = [v[2]/(capacity+1) for v in frame]+[0.]
            multipliers = [max(.5,min(2,1+q[i]-q[i+1])) for i in range(3)]
            if mode=='cost': multipliers=[1.]*3
            if mode=='frozen': multipliers=frozen
            scores=[(lo*m,hi*m) for (lo,hi),m in zip(cost,multipliers)]
            out = tuple(int(row['weight_'+a]) for a in 'abc')
            observed.add(out)
            for i,(lo,hi) in enumerate(scores):
                target=(.05+.85*lo/(lo+sum(v[1] for j,v in enumerate(scores) if j!=i)),
                        .05+.85*hi/(hi+sum(v[0] for j,v in enumerate(scores) if j!=i)))
                weights = list(weights)
                weights[i] = blend(weights[i],target,last_tick,calc)
                low=math.floor(3000*weights[i][0]-1e-8)
                high=math.ceil(3000*weights[i][1]+1e-8)
                widths.append(high-low)
                if not low<=out[i]<=high:
                    failures.append((int(row['epoch']),i,out[i],low,high))
            last_tick=calc
    return {'id':spec['id'],'mode':mode,'healthy_ticks':ticks,'distinct_outputs':len(observed),
            'median_interval_width_weight_units':statistics.median(widths),
            'out_of_bounds_components':len(failures),'first_mismatches':repr(failures[:3])}


def gate_probe():
    original=ROOT/'results/observer-lock-20261211-NjdYWwrd/kernel-check-outside'
    with tempfile.TemporaryDirectory(prefix='bpos-full-gate-') as tmp:
        p=Path(tmp)
        base=analyze_run(original)
        for name in [*base['input_sha256'],'manifest.json']:
            shutil.copyfile(original/name,p/name)
        # Model a producer of valid equal weights in a run labelled Full.
        for name,fields in [('weights.csv',[f'{prefix}_{stage}' for prefix in ('weight','published') for stage in 'abc']),
                            ('kernel.csv',['w_a','w_b','w_c','effective_weight'])]:
            with (p/name).open() as stream:
                reader=csv.DictReader(stream)
                cols=reader.fieldnames
                rows=list(reader)
            for row in rows:
                for field in fields:
                    row[field]='1000'
            with (p/name).open('w',newline='') as stream:
                writer=csv.DictWriter(stream,fieldnames=cols)
                writer.writeheader()
                writer.writerows(rows)
        log=p/'controller.log'
        log.write_text(re.sub(r'weights=\[[^\]]+\]','weights=[1000, 1000, 1000]',log.read_text()))
        changed=analyze_run(p)
        keys=('passed','full_integration_verified','healthy_output_vectors','issues')
        return {'original':{k:base[k] for k in keys},'simulated_equal_output':{k:changed[k] for k in keys}}


if __name__=='__main__':
    probe=gate_probe()
    (OUT/'validation-probe.json').write_text(json.dumps(probe,indent=2)+'\n')
    print(probe,flush=True)
    for campaign, path in CAMPAIGNS.items():
        config=json.loads((path/'plan.json').read_text())
        rows=[check(path/'runs'/s['id'],s,config['configuration']['capacity'])
              for s in config['runs'] if s['mode'] not in ('static','equal')]
        with (OUT/(campaign+'-weights.csv')).open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=rows[0].keys(),lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)
        print(campaign,len(rows),sum(r['healthy_ticks'] for r in rows),
              sum(r['out_of_bounds_components'] for r in rows),flush=True)
