"""Recompute dispatch measurements, corruption checks, or historical score checks."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys
import tempfile

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from analyze_integration import analyze_run
from analyze_pipeline import analyze
from analyze_weight_step import interpolate


def read(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def allocation(name, active):
    path = OUT / name
    proof = json.loads((path / 'integration.json').read_text())
    assert proof['full_integration_verified'] and proof['kernel_cpu_charge']['verified']
    weights = proof['static_weights_on_qualified_ticks']
    observations = read(path / 'requests.observations.csv')
    frames = [[r for r in observations if int(r['stage']) == s and r['healthy'] == '1'] for s in range(3)]
    starts, ends = [], []
    for stage in range(active):
        request = active - stage
        transitions = read(path / f'requests.stage-{stage}.csv')
        starts.append(int(next(r['observed_ns'] for r in transitions if int(r['id']) == request)))
        ends.append(int(next(r['last_sample_ns'] for r in frames[stage] if int(r['count']) == request + 1)))
    lo, hi = max(starts) + 50_000_000, min(ends) - 50_000_000
    result = dict(raw_overlap_ns=min(ends) - max(starts), expected_weights=weights,
                  raw_evidence_sha256=proof['input_sha256'])
    if hi <= lo:
        return result | {'measured': False, 'reason': 'prespecified jobs lack a trimmed overlap'}
    events = [r for r in read(path / 'kernel.csv') if lo <= int(r['start_ns']) and int(r['stop_ns']) <= hi]
    assert all(r['runnable'] == '1' and r['reason'] == '0' and
               int(r['effective_weight']) == weights[int(r['stage'])] for r in events)
    assert {int(r['stage']) for r in events} == set(range(active))
    kernel, observer = [], []
    for stage, stage_rows in enumerate(frames):
        inside = [r for r in stage_rows if lo <= int(r['time_ns']) <= hi]
        assert len(inside) > 5
        if stage >= active:
            assert all(r['held'] == '0' and r['worker_state'] == '1' for r in inside)
            continue
        assert all(r['held'] == '1' and r['worker_state'] == '2' and int(r['os_state']) == ord('R') for r in inside)
        points = [(int(r['time_ns']), int(r['cpu_ns'])) for r in stage_rows]
        observer.append(interpolate(points, hi) - interpolate(points, lo))
        kernel.append(sum(int(r['exec_stop_ns']) - int(r['exec_start_ns']) for r in events if int(r['stage']) == stage))
    return result | dict(measured=True, window_ns=[lo, hi], events=len(events),
                         kernel_percent=[100 * x / sum(kernel) for x in kernel],
                         observer_percent=[100 * x / sum(observer) for x in observer])


def contradictory_scores():
    source = ROOT / 'results/evaluation-fixes-20261211-ogFQkz2k/full-arm64-105'
    baseline = analyze_run(source)
    assert baseline['full_integration_verified']
    leaders = {int(r['id']) for r in read(source / 'requests.stage-2.csv')}
    admissions = {int(r['id']): int(r['admitted_ns']) for r in read(source / 'requests.admissions.csv')}
    completions = read(source / 'requests.completions.csv')
    previous = 0
    for r in completions:
        i = int(r['id'])
        previous = max(previous + 1, int(r['finished_ns']) if i in leaders else admissions[i])
        r['finished_ns'] = str(previous)
    result = {'source': str(source.relative_to(ROOT)), 'original_primary': baseline['completion']['primary']}
    for label, alter_table in [('journal', False), ('journal_and_table', True)]:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            replacements = {'requests.completions.csv': completions}
            if alter_table:
                final = read(source / 'requests.csv')
                for row in final:
                    row['finished_ns'] = completions[int(row['id'])]['finished_ns']
                    row['latency_ms'] = (int(row['finished_ns']) - int(row['intended_ns'])) / 1e6
                replacements['requests.csv'] = final
            for f in source.iterdir():
                if f.name not in replacements:
                    (path / f.name).symlink_to(f)
            for filename, rows in replacements.items():
                with (path / filename).open('x') as f:
                    writer = csv.DictWriter(f, fieldnames=list(rows[0]))
                    writer.writeheader()
                    writer.writerows(rows)
            checked = analyze_run(path)
            metric = checked['completion']
            assert not checked['passed'] and not checked['full_integration_verified']
            assert metric['status'] == 'invalid' and metric['primary'] is None and metric['secondary'] is None
            result[label] = dict(issues=metric['issues'], primary=metric['primary'],
                                 changed_file_sha256={k: hashlib.sha256((path / k).read_bytes()).hexdigest()
                                                      for k in replacements})
    return result


def archives():
    cohorts = {'december': ('vm-reevaluation-20261210-RpyVrITt/evaluation', 630),
               'observer': ('observer-lock-20261211-NjdYWwrd/campaign', 120)}
    result = {}
    for name, (directory, expected_runs) in cohorts.items():
        runs = sorted((OUT.parent / directory / 'runs').glob('*/verification.json'))
        assert len(runs) == expected_runs
        total = 0
        for receipt in runs:
            path = receipt.parent
            before = json.loads((path / 'analysis.json').read_text())
            checked = analyze(path / 'manifest.csv', path / 'requests.arrivals.csv', path / 'requests.completions.csv')
            assert checked['status'] == 'complete', (path, checked['issues'])
            assert all(before[k] == checked[k] for k in ('primary', 'secondary')), path
            total += checked['coverage']['completion_records']
        result[name] = dict(runs=len(runs), matched_completion_records=total)
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--archives', action='store_true')
    args = parser.parse_args()
    if args.archives:
        report = archives()
    else:
        report = {name: allocation(name, active) for name, active in
                  [('favor-a-repeat', 2), ('favor-b-repeat', 2), ('equal', 2), ('three-favor-a', 3), ('three-favor-b', 3)]}
        report['corruption_checks'] = contradictory_scores()
        report['integration_replay'] = {}
        for name in ('favor-a-repeat','favor-b-repeat','equal','three-favor-a','three-favor-b','full-105'):
            path = OUT / name
            checked = analyze_run(path)
            original = json.loads((path / 'integration.json').read_text())
            assert checked['full_integration_verified'] and checked['input_sha256'] == original['input_sha256']
            assert checked['completion'] == json.loads((path / 'analysis.json').read_text())
            assert checked['input_sha256']['requests.csv'] == checked['completion']['input_sha256']['requests']
            report['integration_replay'][name] = {'passed': True, 'verified_kernel_events': checked['kernel_event_count']}
        raw = read(OUT / 'full-105/kernel.csv')
        report['full-105'] = dict(events=len(raw), max_grant_ns=max(int(r['slice_ns']) for r in raw),
                                  max_remaining_ns=max(int(r['remaining_slice_ns']) for r in raw))
    print(json.dumps(report, indent=2))
