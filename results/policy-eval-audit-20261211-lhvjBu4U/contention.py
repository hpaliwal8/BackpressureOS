"""Check sampled runnable dwell against exact overlap of unfinished request lifetimes."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import statistics

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
STUDY = OUT.parent/'vm-reevaluation-20261210-RpyVrITt/evaluation'

def rows(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def measure(path):
    files = ['requests.arrivals.csv', 'requests.completions.csv', 'requests.observations.csv', 'integration.json']
    arrivals, completions, observations = [rows(path/f) for f in files[:3]]
    receipt = json.loads((path/files[3]).read_text())
    assert receipt['passed']
    hashes = {f:digest(path/f) for f in files}
    assert all(receipt['input_sha256'][f] == hashes[f] for f in files[:3])
    begin = min(int(r['intended_ns']) for r in arrivals)
    end = max(int(r['finished_ns']) for r in completions)
    ids = {int(r['id']):int(r['intended_ns']) for r in arrivals}
    assert len(ids) == len(completions) == len(arrivals)
    changes = Counter()
    for r in completions:
        t0, t1 = ids.pop(int(r['id'])), int(r['finished_ns'])
        assert t0 <= t1
        changes[t0] += 1
        changes[t1] -= 1
    assert not ids
    frames = defaultdict(list)
    for r in observations:
        frames[int(r['time_ns'])].append(r)
    times = sorted(frames)
    assert times[0] <= begin < end <= times[-1]
    for t in times:
        assert {int(r['stage']) for r in frames[t]} == {0,1,2}
    # Each interval has constant outstanding count and the same carried-forward observer frame.
    boundaries = sorted(set(changes) | {t for t in times if begin < t < end})
    frame = max(t for t in times if t <= begin)
    seen = Counter()
    unfinished = 0
    for left,right in zip(boundaries,boundaries[1:]):
        unfinished += changes.get(left, 0)
        if left in frames:
            frame = left
        block = frames[frame]
        active = sum(int(r['os_state']) == ord('R') and int(r['worker_state']) != 4 for r in block)
        computing = sum(int(r['os_state']) == ord('R') and int(r['worker_state']) == 2 and int(r['held']) == 1 for r in block)
        d = right-left
        seen['span_ns'] += d
        if unfinished >= 2: seen['multiple_unfinished_ns'] += d
        if active >= 2:
            seen['multiple_runnable_dwell_ns'] += d
            if unfinished == 0: seen['runnable_dwell_with_no_request_ns'] += d
            if unfinished < 2: seen['runnable_dwell_below_two_requests_ns'] += d
        if computing >= 2: seen['multiple_computing_dwell_ns'] += d
    assert unfinished+changes[end] == 0 and seen['span_ns'] == end-begin
    original = receipt['observer']
    assert original['sampled_interval_covered_ns'] == seen['span_ns']
    assert abs(original['sampled_two_or_more_runnable_fraction'] -
               seen['multiple_runnable_dwell_ns']/seen['span_ns']) < 1e-12
    return {'path':str(path.relative_to(ROOT)), 'sha256':hashes, **seen}

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', type=Path, help='Measure a single archived run instead of the December Linux controls')
    target = parser.parse_args().run
    if target is not None:
        print(json.dumps(measure(target.resolve()), indent=2))
        raise SystemExit
    per_regime = {}
    for regime in ('quiet','contended','queue_building'):
        trials = [measure(p) for p in sorted((STUDY/'runs').glob(f'*-{regime}-linux'))]
        assert len(trials) == 30
        fields = ('multiple_unfinished_ns','multiple_runnable_dwell_ns','runnable_dwell_below_two_requests_ns',
                  'runnable_dwell_with_no_request_ns','multiple_computing_dwell_ns')
        per_regime[regime] = {'trials':trials,'mean_fraction_of_run':{
            field:statistics.mean(t.get(field,0)/t['span_ns'] for t in trials) for field in fields},
            'share_of_reported_runnable_dwell_below_two_requests':(
                sum(t.get('runnable_dwell_below_two_requests_ns',0) for t in trials) /
                sum(t.get('multiple_runnable_dwell_ns',0) for t in trials))}
    print(json.dumps(per_regime,indent=2))
