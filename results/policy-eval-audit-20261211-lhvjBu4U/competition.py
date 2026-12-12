"""Recheck allocation probe clocks and the CPU length of granted intervals under contention."""
from bisect import bisect_left, bisect_right
import json
from pathlib import Path
from statistics import median
import sys

OUT = Path(__file__).resolve().parent
FINAL = OUT.parent / 'solo-dispatch-fixes-20261211-ovGmoP60' / 'final'
sys.path.insert(0, str(OUT.parents[1] / 'scripts'))
from analyze_weight_step import active_workers, read_csv
from gates import digest

NS = 1_000_000_000


def brackets(events, samples):
    workers = {}
    for tid in sorted({s['tid'] for s in samples}):
        trace = [e for e in events if e['tid'] == tid]
        starts = [e['read_begin_ns'] for e in trace]
        stops = [e['stop_ns'] for e in trace]
        assert all(stop <= start for stop, start in zip(stops, starts[1:]))
        checked = unbracketed = violations = 0
        first = None
        for sample in (s for s in samples if s['tid'] == tid):
            left = bisect_right(stops, sample['begin_ns']) - 1
            right = bisect_left(starts, sample['end_ns'])
            if left < 0 or right >= len(trace):
                unbracketed += 1
                continue
            low, high = trace[left]['exec_stop_ns'], trace[right]['exec_start_ns']
            checked += 1
            if not low <= sample['cpu_ns'] <= high:
                violations += 1
                if first is None:
                    first = dict(sample=sample, bounds=[low, high])
        workers[tid] = dict(bracketed=checked, edges=unbracketed, outside=violations, first=first)
    return workers


def distribution(values):
    above = sum(v >= 1_500_000 for v in values)
    return dict(intervals=len(values), median_cpu_ns=median(values), maximum_cpu_ns=max(values),
                at_least_1_5_ms=above, fraction_at_least_1_5_ms=above/len(values))


def measure():
    result = {'clock_checks': {}, 'competition_phases': {}, 'competition_inputs': {}}
    all_service = []
    for suite in ('steps', 'competition-repeat', 'solo'):
        assert json.loads((FINAL / suite / 'verification.json').read_text())['passed']
        for trial in sorted((FINAL / suite).glob('trial-*')):
            assert json.loads((trial / 'analysis.json').read_text())['passed']
            events = read_csv(trial / 'kernel.csv')
            samples = read_csv(trial / 'cpu_samples.csv')
            tag = str(trial.relative_to(FINAL))
            result['clock_checks'][tag] = dict(
                workers=brackets(events, samples), kernel_sha256=digest(trial / 'kernel.csv'),
                cpu_samples_sha256=digest(trial / 'cpu_samples.csv'))
            if suite != 'competition-repeat':
                continue
            result['competition_inputs'][tag] = {'phases_sha256': digest(trial / 'phases.csv'),
                                                 'analysis_sha256': digest(trial / 'analysis.json')}
            for phase in read_csv(trial / 'phases.csv'):
                name = phase['phase']
                lo, hi = phase['start_ns'] + NS, min(phase['end_ns'], phase['start_ns'] + 5*NS)
                active = set(range(active_workers(name)))
                assert len(active) >= 2
                selected = [e for e in events if lo <= e['read_begin_ns'] and e['stop_ns'] <= hi]
                observed = [s for s in samples if lo <= s['begin_ns'] and s['end_ns'] <= hi]
                assert {s['stage'] for s in observed} == {0, 1, 2}
                assert all(s['state'] == ('R' if s['stage'] in active else 'S') for s in observed)
                assert all(e['runnable'] == 1 and e['reason'] == 0 and e['stage'] in active for e in selected)
                values = [e['exec_stop_ns'] - e['exec_start_ns'] for e in selected
                          if e['slice_ns'] == 1_000_000 and e['remaining_slice_ns'] == 0 and not e['renewed']]
                result['competition_phases'][f'{tag}/{name}'] = distribution(values)
                all_service.extend(values)
    result['all_qualifying_competition_intervals'] = distribution(all_service)
    return result


if __name__ == '__main__':
    print(json.dumps(measure(), indent=2))
