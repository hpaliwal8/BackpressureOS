"""Check real CPU/timing measurements, then exercise two production gates on fixtures.

Run with python3 audit_diagnostics.py NEW_OUTPUT.json. Source evidence is read only.
"""
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import statistics
import sys
import tempfile


ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / 'results'
EXPECTED = {'equal_before':(1,1,1), 'favor_a':(2,1,1), 'favor_b':(1,2,1), 'equal_after':(1,1,1)}
HASHES = {}


def raw(path):
    data = path.read_bytes()
    HASHES[str(path.relative_to(ROOT))] = hashlib.sha256(data).hexdigest()
    return data


def table(path):
    return list(csv.DictReader(raw(path).decode().splitlines()))


def service_range(samples, t):
    # A monotonic CPU counter read at an unknown instant inside [begin,end].
    before = max(cpu for begin,end,cpu in samples if end <= t)
    after = min(cpu for begin,end,cpu in samples if begin >= t)
    return before, after


def cpu_allocation():
    windows = []
    for trial in sorted((RESULTS / 'post-reboot-backend-002/steps').glob('trial-*')):
        phases = table(trial / 'phases.csv')
        samples = defaultdict(list)
        for row in table(trial / 'cpu_samples.csv'):
            samples[int(row['stage'])].append(tuple(int(row[k]) for k in ('begin_ns','end_ns','cpu_ns')))
        kernel = [(int(r['stage']),int(r['start_ns']),int(r['stop_ns'])) for r in table(trial/'kernel.csv')]
        official = {p['phase']:p for p in json.loads(raw(trial/'analysis.json'))['phases']}
        workers = table(trial/'workers.csv')
        assert [int(w['worker_cpu']) for w in workers] == [1,1,1]
        for row in phases:
            name = row['phase']
            if name == 'expiry':
                continue
            start = int(row['start_ns']) + 1_000_000_000
            end = start + 4_000_000_000
            assert end <= int(row['end_ns'])
            bounds, elapsed = [], []
            for stage in range(3):
                lo0, hi0 = service_range(samples[stage],start)
                lo1, hi1 = service_range(samples[stage],end)
                bounds.append((lo1-hi0,hi1-lo0))
                elapsed.append(sum(max(0,min(b,end)-max(a,start)) for s,a,b in kernel if s == stage))
            # Extreme shares follow from the monotone counter bounds for each worker.
            # No interpolation or model of how workers divided time between samples.
            share_bounds = []
            for stage,(low, high) in enumerate(bounds):
                other = [b for s,b in enumerate(bounds) if s != stage]
                share_bounds.append([100*low/(low+sum(v[1] for v in other)),
                                     100*high/(high+sum(v[0] for v in other))])
            target = [100*w/sum(EXPECTED[name]) for w in EXPECTED[name]]
            kernel_shares = [100*v/sum(elapsed) for v in elapsed]
            reported = [100*v for v in official[name]['shares']]
            assert all(a <= s <= b for (a,b),s in zip(share_bounds,reported))
            assert all(max(abs(a-t),abs(b-t)) < 5 for (a,b),t in zip(share_bounds,target))
            windows.append(dict(trial=trial.name,phase=name,thread_cpu_percent=reported,
                                monotone_counter_bounds_percent=share_bounds,
                                kernel_elapsed_percent=kernel_shares,target_percent=target,
                                thread_cpu_utilization=official[name]['cpu_utilization']))
    assert len(windows) == 12
    return {'windows':windows,'max_cpu_error_from_target_pp':max(
                abs(s-t) for w in windows for s,t in zip(w['thread_cpu_percent'],w['target_percent'])),
            'max_possible_error_from_target_within_sampling_brackets_pp':max(
                abs(s-t) for w in windows for pair,t in zip(w['monotone_counter_bounds_percent'],w['target_percent']) for s in pair),
            'max_thread_cpu_vs_callback_elapsed_difference_pp':max(
                abs(s-t) for w in windows for s,t in zip(w['thread_cpu_percent'],w['kernel_elapsed_percent'])),
            'real_single_cpu_utilization_range':[min(w['thread_cpu_utilization'] for w in windows),
                                                 max(w['thread_cpu_utilization'] for w in windows)]}


def control_ticks():
    recent = RESULTS/'review-regressions-20261204-rLURLk1v/campaign/runs'
    controller = ROOT/'target/release/bpos-controller'
    current_binary = hashlib.sha256(controller.read_bytes()).hexdigest()
    ticks = {}
    for folder in sorted(recent.iterdir()):
        binary_info = json.loads(raw(folder/'binary-sha256.json'))
        assert current_binary in binary_info.values()
        healthy = [r for r in table(folder/'weights.csv') if r['health'] == 'healthy' and r['backend_ok'] == '1']
        gap = [int(r['update_begin_ns'])-int(r['time_ns']) for r in healthy]
        ticks[folder.name] = dict(healthy=len(gap),equal_timestamps=gap.count(0),median_gap_us=statistics.median(gap)/1000)
    return {'current_controller_binary_sha256':current_binary,'recent_runs':ticks}


def publication_measurements():
    root = RESULTS/'m5-overhead-001'
    recorded = {(r['run_id'],int(r['epoch'])):r for r in table(root/'analysis/publication-latency.csv')}
    seen = set()
    widths, overlaps = [], []
    published_count = same_duration = 0
    for folder in sorted(root.glob('pair-*-on')):
        controls = {int(r['epoch']):r for r in table(folder/'weights.csv') if r['backend'] == 'bpos' and r['backend_ok'] == '1'}
        published_count += len(controls)
        same_duration += sum(float(r['backend_update_us']) == float(r['map_update_us']) for r in controls.values())
        bounds = {}
        for r in table(folder/'kernel.csv'):
            if r['present'] != '1':
                continue
            epoch = int(r['epoch'])
            p = controls[epoch]
            assert int(r['updated_mono_ns']) == int(p['update_begin_ns'])
            assert [r['w_'+stage] for stage in 'abc'] == [p['published_'+stage] for stage in 'abc']
            a, b = int(r['read_begin_ns']), int(r['read_ns'])
            assert a <= b
            old = bounds.get(epoch,(a,b))
            bounds[epoch] = min(a,old[0]),min(b,old[1])
        for epoch,(first_begin,first_end) in bounds.items():
            key = (folder.name,epoch)
            seen.add(key)
            start = int(controls[epoch]['update_begin_ns'])
            end = int(controls[epoch]['update_end_ns'])
            assert int(recorded[key]['first_read_ns']) == first_end
            low, high = max(0,first_begin-end)/1000, (first_end-start)/1000
            assert 0 <= low <= high
            widths.append(high-low)
            if first_end < end:
                assert recorded[key]['lag_anchor'] == 'update_begin_read_during_syscall'
                overlaps.append({'run':folder.name,'epoch':epoch,'lower_us':low,'upper_us':high,
                                 'exported_nonnegative_us':float(recorded[key]['first_consume_nonnegative_lag_us'])})
    assert seen == recorded.keys()
    return {'successful_publications':published_count,'epochs_with_captured_reads':len(seen),
            'overlapping_first_reads':overlaps,'overlap_count':len(overlaps),
            'archived_equal_map_and_full_backend_duration_rows':same_duration,
            'median_width_of_visibility_delay_bounds_us':statistics.median(widths),
            'max_width_of_visibility_delay_bounds_us':max(widths)}


def exercise_gates():
    # Here the production analyzers are the subjects of the tests. All mutations
    # are to generated fixtures in temporary directories.
    sys.path.insert(0,str(ROOT/'scripts'))
    from test_campaign_analysis import CampaignReceiptTests, MODES, analyze_campaign
    from test_weight_analysis import AnalysisTests

    tests = CampaignReceiptTests()
    conditions = {}
    with tempfile.TemporaryDirectory() as temp:
        path, plan = tests.create_plan(temp, MODES, blocks=2, role='evaluation')
        plan['configuration'].update(phase_seconds=1,rates={'test':1},ops_per_ms=1,window_ns=1_500_000_000)
        for label, count, rate in [('matching',2,1),('wrong_phase_count',6,1),('wrong_rate',2,4)]:
            plan['configuration'].update(phases=count,rates={'test':rate})
            tests.freeze(path,plan)
            result = analyze_campaign(path,resamples=10)
            conditions[label] = {'declared_phases':count,'declared_jobs_per_second':rate,
                                 'actual_phases':2,'actual_jobs_per_second':1,'gate_complete':result['complete'],
                                 'accepted_runs':result['usable_runs'],'issues':result['issues'],
                                 'observed_transition_counts':sorted({r['transition_count'] for r in result['runs']})}

    test = AnalysisTests()
    test.setUp()
    try:
        def double_counters(rows):
            for row in rows:
                row['cpu_ns'] = str(2*int(row['cpu_ns']))
        result = test.mutate('cpu_samples.csv',double_counters)
        bad_cpu = {'gate_passed':result['passed'],'violations':result['violations'],
                   'measured_utilization':[r['cpu_utilization'] for r in result['phases'] if 'cpu_utilization' in r]}
    finally:
        test.doCleanups()
    return {'frozen_workload':conditions,'doubled_single_cpu_counters':bad_cpu}


def main():
    report = {'actual_cpu_allocation':cpu_allocation(),'controller_timing':control_ticks(),
              'publication_timing':publication_measurements(),'synthetic_gate_checks':exercise_gates()}
    report['diagnostic_input_sha256'] = HASHES
    with Path(sys.argv[1]).open('x') as out:
        json.dump(report,out,indent=2)
        out.write('\n')
    for name, value in report.items():
        if name != 'diagnostic_input_sha256':
            print(name, {k:v for k,v in value.items() if k not in ('windows','overlapping_first_reads')})


if __name__ == '__main__':
    main()
