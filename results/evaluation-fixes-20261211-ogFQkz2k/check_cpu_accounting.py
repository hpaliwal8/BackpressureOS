"""Offline cross-check of Full's worker CPU counters and Linux slice decrements."""
from bisect import bisect_left, bisect_right
import argparse
import csv
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def rows(run, name):
    with (run / name).open(newline='') as stream:
        return list(csv.DictReader(stream))


def integers(row):
    return {key: int(value) for key, value in row.items()}


def service(event):
    return event['exec_stop_ns'] - event['exec_start_ns']


def slice_comparison(events):
    partial = [e for e in events if 0 < e['remaining_slice_ns'] < e['slice_ns']]
    deltas = [e['slice_ns'] - e['remaining_slice_ns'] for e in partial]
    return {
        'events': len(events),
        'service_ns': sum(map(service, events)),
        'partial_slices': len(partial),
        'partial_service_ns': sum(map(service, partial)),
        'partial_slice_decrement_ns': sum(deltas),
        'partial_callback_elapsed_ns': sum(e['stop_ns'] - e['start_ns'] for e in partial),
        'partial_mismatches': sum(service(e) != delta for e, delta in zip(partial, deltas)),
    }


def stage_check(events, observations, healthy_epochs, first, last):
    events.sort(key=lambda e: e['start_ns'])
    starts = [e['start_ns'] for e in events]
    stops = [e['stop_ns'] for e in events]
    tid, = {e['tid'] for e in events}
    assert {o['tid'] for o in observations if o['tid']} == {tid}
    assert all(a <= b for a, b in zip(stops, starts[1:]))

    def bounds(t0, t1):
        # Monotone cumulative CPU. A sample during an event may observe any
        # value between the surrounding stopped and next running readings.
        prior, following = bisect_right(stops, t0)-1, bisect_left(starts, t1)
        if prior < 0 or following == len(events):
            return None
        return events[prior]['exec_stop_ns'], events[following]['exec_start_ns']

    seen = exact = outside = unavailable = 0
    for row in observations:
        if row['tid'] != tid or not row['healthy'] or row['worker_state'] == 4:
            continue
        limits = bounds(row['time_ns'], row['time_ns'] + row['observation_duration_ns'])
        if limits is None:
            unavailable += 1
            continue
        lo, hi = limits
        seen += 1
        exact += lo == row['cpu_ns'] == hi
        outside += not lo <= row['cpu_ns'] <= hi
    final = observations[-1]
    assert final['worker_state'] == 4 and final['tid'] == tid
    selected, resumes = [], []
    for i, e in enumerate(events):
        if e['epoch'] in healthy_epochs and e['reason'] == 0 and first <= e['start_ns'] <= e['stop_ns'] <= last:
            selected.append(e)
            if i > 0 and not events[i-1]['runnable']:
                resumes.append(e)
    fully_contained = sum(service(e) for e in events if first <= e['start_ns'] <= e['stop_ns'] <= last)
    overlapping = sum(service(e) for e in events if e['start_ns'] <= last and e['stop_ns'] >= first)
    return {
        'tid': tid,
        'lifetime': {
            'events': len(events),
            'pre_enrollment_cpu_ns': events[0]['exec_start_ns'],
            'charged_cpu_ns': sum(map(service, events)),
            'last_exec_stop_ns': events[-1]['exec_stop_ns'],
            'final_worker_schedstat_cpu_ns': final['cpu_ns'],
            'last_exec_stop_minus_final_worker_read_ns': events[-1]['exec_stop_ns'] - final['cpu_ns'],
            'discontinuities_between_stops_and_next_starts': sum(
                a['exec_stop_ns'] != b['exec_start_ns'] for a, b in zip(events, events[1:])),
        },
        'active_observer_samples': {
            'compared': seen,
            'matched_to_single_value': exact,
            'outside_cpu_bounds': outside,
            'missing_bracketing_events': unavailable,
        },
        'all_work_interval_charged_service_bounds_ns': [fully_contained, overlapping],
        'healthy_work_interval': {
            'all': slice_comparison(selected),
            'blocked_or_exited_at_stop': slice_comparison([e for e in selected if not e['runnable']]),
            'still_runnable_at_stop': slice_comparison([e for e in selected if e['runnable']]),
            'first_run_after_nonrunnable_stop': slice_comparison(resumes),
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run', nargs='?', type=Path, default=ROOT / 'full-105')
    run = parser.parse_args().run
    sources = ['kernel.csv','weights.csv','requests.arrivals.csv','requests.completions.csv',
               'requests.observations.csv','integration.json']
    proof = json.loads((run/'integration.json').read_text())
    assert proof['full_integration_verified'] and proof['kernel_counters']['event_drops'] == 0
    events = [integers(e) for e in rows(run, 'kernel.csv')]
    obs = [integers(o) for o in rows(run, 'requests.observations.csv')]
    healthy_epochs = {int(r['epoch']) for r in rows(run, 'weights.csv') if r['health'] == 'healthy'}
    first = min(int(r['intended_ns']) for r in rows(run, 'requests.arrivals.csv'))
    last = max(int(r['finished_ns']) for r in rows(run, 'requests.completions.csv'))
    result = {
        'input_sha256': {name:hashlib.sha256((run/name).read_bytes()).hexdigest() for name in sources},
        'work_interval_ns': [first, last],
        'scope': 'One diagnostic Full run. First arrival through last request completion. Healthy comparisons use fully enclosed events with a valid weight from a healthy epoch.',
        'cpu_clock_comparison': 'Active worker /proc/TID/schedstat readings are bracketed by the last stopped counter before observation began and the next running counter after acquisition ended. The final worker self-read precedes exit and final cleanup.',
        'slice_comparison': 'An uncensored partial slice retains positive time strictly below its starting grant. Only such slices supply a positive decrement for comparison. A nonrunnable stop marks blocking or exit. A subsequent running callback for that same TID marks return after blocking. This resumption group overlaps the stop groups.',
        'stages': {str(i):stage_check([e for e in events if e['stage'] == i],
                                      [o for o in obs if o['stage'] == i], healthy_epochs, first, last)
                   for i in range(3)},
    }
    for stage in result['stages'].values():
        life = stage['lifetime']
        assert life['discontinuities_between_stops_and_next_starts'] == 0
        assert life['last_exec_stop_ns'] == life['pre_enrollment_cpu_ns'] + life['charged_cpu_ns']
        assert stage['active_observer_samples']['outside_cpu_bounds'] == 0
        for group in stage['healthy_work_interval'].values():
            assert group['partial_slices'] > 0 and group['partial_mismatches'] == 0
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()
