"""Offline dispatch, CPU-accounting, and calibration probes. Preserves the run directories."""
import csv
import hashlib
import json
from pathlib import Path
import statistics
import subprocess
import sys
import tempfile

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
RESULTS = ROOT / 'results'
CURRENT = RESULTS / 'dispatch-fixes-20261211-MxuCIX4d'
PREVIOUS = RESULTS / 'scheduling-audit-20261211-M77vnr5v'
STUDY = RESULTS / 'vm-reevaluation-20261210-RpyVrITt'
sys.path.insert(0, str(ROOT / 'scripts'))
from analyze_campaign import frozen_design_issues
from analyze_integration import analyze_run


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def events(path):
    return [{key: int(value) for key, value in row.items()} for row in rows(path / 'kernel.csv')]


def solo(path):
    # After the first A job begins and before its first handoff to B,
    # only A can compute. Trim both ends as in the earlier overlap audit.
    lo = int(rows(path / 'requests.stage-0.csv')[0]['observed_ns']) + 50_000_000
    hi = int(rows(path / 'requests.stage-1.csv')[0]['observed_ns']) - 50_000_000
    observer_rows = rows(path / 'requests.observations.csv')
    first_finished = next(int(r['last_sample_ns']) for r in observer_rows if r['stage']=='0' and r['count']=='1')
    assert hi < first_finished and hi < int(rows(path/'requests.arrivals.csv')[1]['intended_ns'])
    trace = events(path)
    complete = [e for e in trace if lo <= e['start_ns'] and e['stop_ns'] <= hi]
    overlapping = [e for e in trace if e['start_ns'] < hi and lo < e['stop_ns']]
    assert overlapping and all(e['stage'] == 0 for e in overlapping)
    observations = [r for r in observer_rows
                    if lo <= int(r['time_ns']) <= hi and r['healthy'] == '1']
    assert all(r['os_state'] == str(ord('R') if r['stage'] == '0' else ord('S'))
               and r['worker_state'] == ('2' if r['stage'] == '0' else '1') for r in observations)
    assert {r['stage'] for r in observations} == {'0','1','2'}
    gaps = [b['start_ns'] - a['stop_ns'] for a, b in zip(complete, complete[1:])]
    assert all(v >= 0 for v in gaps)
    return dict(path=str(path.relative_to(ROOT)), manifest=digest(path/'manifest.csv'),
                kernel=digest(path/'kernel.csv'), observations=digest(path/'requests.observations.csv'),
                interval_ns=[lo, hi], overlapping_runs=len(overlapping), complete_runs=len(complete),
                complete_exhausted_runnable=sum(e['remaining_slice_ns'] == 0 and e['runnable'] == 1 for e in complete),
                healthy_frames=len(observations)//3, intervening_gaps=len(gaps), total_gap_ns=sum(gaps),
                median_gap_ns=statistics.median(gaps) if gaps else None)


def same_worker(path):
    trace = events(path)
    windows = json.loads((path/'analysis.json').read_text())['primary']['transitions']
    selected = [(a, b) for a, b in zip(trace,trace[1:])
                if a['stage'] == b['stage'] and a['runnable'] and a['remaining_slice_ns'] == 0]
    in_windows = [(a,b) for a,b in selected if any(t['start_ns'] <= a['stop_ns']
                  and b['start_ns'] <= t['end_ns'] for t in windows)]
    return {'count': len(selected), 'gap_ns': sum(b['start_ns'] - a['stop_ns'] for a,b in selected),
            'within_scored_windows': len(in_windows),
            'gap_ns_within_scored_windows': sum(b['start_ns'] - a['stop_ns'] for a,b in in_windows)}


def cpu_fault(path):
    original = analyze_run(path)
    assert original['full_integration_verified']
    data = rows(path/'kernel.csv')
    stage_c = [r for r in data if r['stage'] == '2']
    actual = sum(int(r['exec_stop_ns']) - int(r['exec_start_ns']) for r in stage_c)
    for row in stage_c:
        row['exec_start_ns'] = row['exec_stop_ns'] = stage_c[0]['exec_start_ns']
        row['vtime_before'] = row['vtime_after'] = '0'
    with tempfile.TemporaryDirectory() as temp:
        probe = Path(temp)
        for entry in path.iterdir():
            if entry.name != 'kernel.csv':
                (probe/entry.name).symlink_to(entry)
        with (probe/'kernel.csv').open('x') as stream:
            writer = csv.DictWriter(stream, fieldnames=list(data[0]))
            writer.writeheader()
            writer.writerows(data)
        changed = analyze_run(probe)
        return dict(source=str(path.relative_to(ROOT)), original_kernel_sha256=digest(path/'kernel.csv'),
                    modified_kernel_sha256=digest(probe/'kernel.csv'), modified_events=len(stage_c),
                    actual_charged_cpu_ns=actual, modified_charged_cpu_ns=0,
                    stage_c_compute_cpu_ns=changed['observer']['worker_totals'][2]['compute_cpu_ns'],
                    passed=changed['passed'], full_integration_verified=changed['full_integration_verified'],
                    cpu_charges_verified=changed['kernel_cpu_charge']['verified'], issues=changed['issues'])


def calibration():
    constants = STUDY / 'calibration/selected-constants.json'
    calibration_hashes = json.loads(constants.read_text())['binary_sha256']
    archived_plan = json.loads((STUDY/'evaluation/plan.json').read_text())
    with tempfile.TemporaryDirectory() as temp:
        directory = Path(temp)/'plan'
        run = subprocess.run([sys.executable,str(ROOT/'scripts/prepare_campaign.py'),'--role','evaluation',
                              '--blocks','1','--constants',str(constants),'--output',str(directory)],
                             check=True, capture_output=True, text=True)
        path = directory/'plan.json'
        plan = json.loads(path.read_text())
        return dict(calibration=str(constants.relative_to(ROOT)), calibration_sha256=digest(constants),
                    historical_calibration_and_evaluation_binaries_match=calibration_hashes == archived_plan['binary_sha256'],
                    prepare_exit=run.returncode, planned_trials=len(plan['runs']), launched_trials=0,
                    mismatches={k:{'calibration':v,'new_plan':plan['binary_sha256'][k]} for k,v in
                                calibration_hashes.items() if plan['binary_sha256'][k]!=v},
                    design_issues=frozen_design_issues(path,plan,digest(path)))


if __name__ == '__main__':
    solo_runs = [solo(p) for p in (CURRENT/'favor-a-repeat',CURRENT/'favor-b-repeat',PREVIOUS/'favor-a',PREVIOUS/'favor-b')]
    assert len({r['manifest'] for r in solo_runs}) == 1
    print(json.dumps(dict(solo=solo_runs, full_105_same_worker=same_worker(CURRENT/'full-105'),
                          cpu_gate=cpu_fault(CURRENT/'full-105'), calibration=calibration()), indent=2))
