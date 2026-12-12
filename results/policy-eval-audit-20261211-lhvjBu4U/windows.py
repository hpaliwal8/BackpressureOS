"""Match scored windows to the first real computation of their new request cohort."""
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
from statistics import median

ROOT = Path(__file__).resolve().parents[2]
STUDY = ROOT / 'results/vm-reevaluation-20261210-RpyVrITt/evaluation'


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    with path.open() as f:
        return list(csv.DictReader(f))


def measure():
    plan = json.loads((STUDY / 'plan.json').read_text())
    status = json.loads((STUDY / 'campaign-status.json').read_text())
    assert status['complete'] and status['plan_sha256'] == digest(STUDY / 'plan.json')
    groups = defaultdict(list)
    inputs = {}
    for spec, record in zip(plan['runs'], status['records'], strict=True):
        assert spec['id'] == record['id'] and record['passed']
        path = STUDY / 'runs' / spec['id']
        receipt = json.loads((path / 'integration.json').read_text())
        assert receipt['passed'] and digest(path / 'integration.json') == record['integration_sha256']
        stage_files = [f'requests.stage-{i}.csv' for i in range(3)]
        hashes = {f: digest(path / f) for f in stage_files}
        assert all(receipt['input_sha256'][f] == h for f, h in hashes.items())
        inputs[spec['id']] = dict(integration_sha256=record['integration_sha256'], stage_sha256=hashes)
        starts = [{int(r['phase']): (int(r['id']), int(r['observed_ns'])) for r in read(path / f)}
                  for f in stage_files]
        for window in receipt['completion']['primary']['transitions']:
            phase = window['phase']
            begin, end = window['start_ns'], window['end_ns']
            markers = [s[phase] for s in starts]
            assert begin < end and all(i == window['arrival_id'] for i, _ in markers)
            times = [t for _, t in markers]
            assert begin <= times[0] <= times[1] <= times[2]
            groups[f"{spec['regime']}/{spec['mode']}"].append(
                dict(run=spec['id'], block=spec['block'], phase=phase, begin=begin, end=end,
                     first_starts=times, area_request_ns=window['area_request_ns']))
    summary = {}
    for name, windows in groups.items():
        assert len(windows) == 150
        summary[name] = dict(
            windows=len(windows),
            started_at_or_after_window_end=[sum(w['first_starts'][i] >= w['end'] for w in windows)
                                            for i in range(3)],
            median_lag_ms=[median((w['first_starts'][i] - w['begin']) / 1e6 for w in windows)
                           for i in range(3)])
    costs = {(w['block'], w['phase']): w for w in groups['contended/cost']}
    marked, net = [], 0
    for w in groups['contended/full']:
        other = costs.pop((w['block'], w['phase']))
        delta = w['area_request_ns'] - other['area_request_ns']
        net += delta
        if w['first_starts'][0] >= w['end']:
            marked.append(dict(full=w['run'], cost=other['run'], phase=w['phase'],
                               paired_difference_request_ns=delta))
    assert not costs
    decomposition = dict(all_window_difference_request_ns=net, late_full_windows=marked,
                         fraction_of_net=sum(r['paired_difference_request_ns'] for r in marked)/net)
    return dict(summary=summary, contended_full_minus_cost=decomposition, windows=groups, source_hashes=inputs)


if __name__ == '__main__':
    print(json.dumps(measure(), indent=2))
