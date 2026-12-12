"""Read existing trials only. Independently integrate arrival and completion counts."""
from bisect import bisect_right
from collections import Counter
import csv
import json
from pathlib import Path
import statistics

OUT = Path(__file__).resolve().parent
RESULTS = OUT.parent
CAMPAIGNS = {
    'december': RESULTS / 'vm-reevaluation-20261210-RpyVrITt/evaluation',
    'observer': RESULTS / 'observer-lock-20261211-NjdYWwrd/campaign',
}


class EventIntegral:
    def __init__(self, times):
        self.times = sorted(times)
        self.prefix = [0]
        for t in self.times:
            self.prefix.append(self.prefix[-1] + t)

    def at(self, t):
        n = bisect_right(self.times, t)
        return t*n - self.prefix[n]


def check(spec, path):
    with (path/'requests.arrivals.csv').open() as stream:
        arrivals = list(csv.DictReader(stream))
    with (path/'requests.completions.csv').open() as stream:
        completions = list(csv.DictReader(stream))
    intended = [int(r['intended_ns']) for r in arrivals]
    finished = [int(r['finished_ns']) for r in completions]
    assert [int(r['id']) for r in arrivals] == [int(r['id']) for r in completions] == list(range(len(intended)))
    assert finished == sorted(finished)
    offered_area, finished_area = EventIntegral(intended), EventIntegral(finished)
    def area(t):
        return offered_area.at(t) - finished_area.at(t)
    edges = [intended[i] for i in range(1, len(intended)) if arrivals[i]['phase'] != arrivals[i-1]['phase']]
    direct = [area(t+1_500_000_000)-area(t) for t in edges]
    saved = json.loads((path/'analysis.json').read_text())
    assert direct == [r['area_request_ns'] for r in saved['primary']['transitions']]
    assert area(finished[-1]) == saved['secondary']['full_area_request_ns']
    seen = Counter()
    latest = None
    worst_empty = (0, 0, 0)
    worst_no_input = (0, 0, 0)
    worst_gap = 0
    with (path/'requests.observations.csv').open() as stream:
        rows = iter(csv.DictReader(stream))
        for a in rows:
            group = [a, next(rows), next(rows)]
            assert [r['stage'] for r in group] == ['0','1','2'] and len({r['time_ns'] for r in group}) == 1
            t = int(a['time_ns'])
            if not intended[0] <= t < finished[-1]: continue
            if latest is not None: worst_gap = max(worst_gap, t-latest)
            latest = t
            if a['healthy'] != '1':continue
            seen['healthy_frames'] += 1
            if a['worker_state'] != '1' or a['queued'] != '0' or a['held'] != '0':continue
            admitted = int(a['count'])
            due = bisect_right(intended, t)
            if due <= admitted: continue
            lag = t - intended[admitted]
            value = (lag, due-admitted, t)
            worst_no_input = max(worst_no_input, value)
            if all(r['queued']=='0' and r['held']=='0' and r['worker_state']=='1' for r in group):
                seen['empty_with_due_frames'] += 1
                seen['empty_over_20ms'] += lag > 20_000_000
                if lag > 20_000_000 and any(edge <= t < edge+1_500_000_000 for edge in edges):
                    seen['empty_over_20ms_in_scored_windows'] += 1
                worst_empty = max(worst_empty, value)
    with (path/'weights.csv').open() as stream:
        controls = list(csv.DictReader(stream))
    cpu_before = [int(r['controller_cpu_ns']) for r, after in zip(controls, controls[1:])
                  if int(after['tick_start_ns']) < intended[0]]
    cpu_total = json.loads((path/'integration.json').read_text())['controller_accounting']['cpu_ms']
    return {'id': spec['id'], 'block': spec['block'], 'mode':spec['mode'], 'regime':spec['regime'],
            'requests':len(arrivals), 'windows':len(edges), 'area_request_ms':sum(direct)/len(direct)/1e6,
            'healthy_frames':seen['healthy_frames'], 'empty_with_due_frames':seen['empty_with_due_frames'],
            'empty_over_20ms':seen['empty_over_20ms'],
            'empty_over_20ms_in_scored_windows':seen['empty_over_20ms_in_scored_windows'],
            'max_empty_overdue_ms':worst_empty[0]/1e6,'due_at_max_empty':worst_empty[1],
            'max_empty_frame_ns':worst_empty[2], 'max_A_empty_overdue_ms':worst_no_input[0]/1e6,
            'max_frame_gap_ms':worst_gap/1e6,
            'controller_logged_ms_before_replay':max(cpu_before, default=0)/1e6,
            'controller_total_reported_ms':cpu_total}


def main():
    for campaign, path in CAMPAIGNS.items():
        specs=json.loads((path/'plan.json').read_text())['runs']
        rows=[check(s,path/'runs'/s['id']) for s in specs]
        with (OUT/(campaign+'.csv')).open('w',newline='') as stream:
            writer=csv.DictWriter(stream,fieldnames=rows[0].keys(),lineterminator='\n')
            writer.writeheader()
            writer.writerows(rows)
        print(campaign, len(rows), 'runs:', sum(r['empty_over_20ms']>0 for r in rows),
              'with an entirely empty pipeline and a request >20ms overdue;', flush=True)
        for r in sorted(rows,key=lambda r:r['max_empty_overdue_ms'],reverse=True)[:3]:
            print(r['id'],r['max_empty_overdue_ms'],r['due_at_max_empty'],flush=True)
        print('median already spent controller CPU fraction',
              statistics.median(r['controller_logged_ms_before_replay']/r['controller_total_reported_ms'] for r in rows),flush=True)


if __name__=='__main__':
    main()
