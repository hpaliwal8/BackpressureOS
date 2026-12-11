"""Reconstruct sampled queue and runnable dwell in the accepted performance runs."""
from collections import defaultdict
import csv
import gzip
from hashlib import sha256
from itertools import groupby
import json
from pathlib import Path
import statistics
import sys


HERE = Path(__file__).resolve().parent
CAMPAIGN = HERE.parents[1] / 'results/m5-evaluation-003'


def main():
    source = json.loads(gzip.decompress((HERE/'current-analysis.json.gz').read_bytes()))
    by_regime = defaultdict(list)
    for run in source['runs']:
        if not run['usable']:
            continue
        directory = CAMPAIGN/'runs'/run['id']
        data = (directory/'requests.observations.csv').read_bytes()
        assert sha256(data).hexdigest() == run['input_sha256']['requests.observations.csv']
        rows = csv.DictReader(data.decode().splitlines())
        groups = groupby(rows, key=lambda r:int(r['time_ns']))
        times, states = [], []
        for timestamp, group in groups:
            frame = sorted(group,key=lambda r:int(r['stage']))
            assert [int(r['stage']) for r in frame] == [0,1,2]
            times.append(timestamp)
            states.append(([int(r['queued']) >= 8 for r in frame],
                           sum(r['os_state'] == '82' and r['worker_state'] != '4' for r in frame)))
        with (directory/'requests.arrivals.csv').open() as stream:
            lo = int(next(csv.DictReader(stream))['intended_ns'])
        hi = lo + run['secondary']['drained_elapsed_ns']
        assert times[0] <= lo < hi <= times[-1]
        full = [0]*3
        contended = max_gap = 0
        for a,b,(queue_full,runnable) in zip(times,times[1:],states):
            assert a < b
            span = max(0,min(b,hi)-max(a,lo))
            if span:
                max_gap = max(max_gap,b-a)
                for stage,flag in enumerate(queue_full):
                    if flag:
                        full[stage] += span
                if runnable >= 2:
                    contended += span
        official = run['integration']['observer']
        assert [lo,hi] == official['interval_ns']
        assert full == [q['sampled_full_ns'] for q in official['queues']]
        assert abs(contended/(hi-lo)-official['sampled_two_or_more_runnable_fraction']) < 1e-12
        by_regime[run['regime']].append((run['id'],full,contended/(hi-lo),max_gap/1e6,
                                         run['secondary']['completed_throughput_per_s']))
    results = {}
    for regime, values in by_regime.items():
        any_full = [identifier for identifier,full,*_ in values if any(full)]
        results[regime] = {
            'usable_runs':len(values),'any_queue_sampled_full_runs':len(any_full),
            'ingress_sampled_full_runs':sum(full[0]>0 for _,full,*_ in values),
            'median_two_or_more_runnable_fraction':statistics.median(r[2] for r in values),
            'max_observation_gap_overlapping_work_ms':max(r[3] for r in values),
            'median_completed_throughput_per_s':statistics.median(r[4] for r in values)}
        if regime == 'quiet':
            results[regime]['any_queue_sampled_full_run_ids'] = any_full
    with Path(sys.argv[1]).open('x') as out:
        json.dump(results,out,indent=2)
        out.write('\n')
    print(json.dumps(results))


if __name__ == '__main__':
    main()
