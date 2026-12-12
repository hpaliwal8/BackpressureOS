"""Count only switch-counter readings entirely inside the first A computation."""
import json
import csv
import hashlib
from pathlib import Path

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def rows(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))

out = Path(__file__).resolve().parent
results = {}
for mode in ('scx','linux'):
    path = out / ('quiet-probe-' + mode)
    receipt = json.loads((path/'verification.json').read_text())
    proof = json.loads((path/'integration.json').read_text())
    assert receipt['passed'] and receipt['cleanup_passed'] and proof['passed']
    assert receipt['configuration']['diagnostics'] is False and not (path/'kernel.csv').exists()
    obs = rows(path/'requests.observations.csv')
    first_finished = next(int(r['last_sample_ns']) for r in obs if r['stage']=='0' and r['count']=='1')
    lo = int(rows(path/'requests.stage-0.csv')[0]['observed_ns']) + 50_000_000
    hi = first_finished - 50_000_000
    assert hi < int(rows(path/'requests.stage-1.csv')[0]['observed_ns'])
    assert hi < int(rows(path/'requests.arrivals.csv')[1]['intended_ns'])
    readings = out / (path.name+'-switches.csv')
    samples = [{k:int(v) for k,v in r.items()} for r in rows(readings) if lo <= int(r['begin_ns']) <= int(r['end_ns']) <= hi]
    assert len(samples) >= 10
    observed = [r for r in obs if lo <= int(r['time_ns']) <= hi]
    assert {r['stage'] for r in observed} == {'0','1','2'}
    assert all(r['healthy']=='1' and (r['worker_state'],r['os_state'])==
               (('2',str(ord('R'))) if r['stage']=='0' else ('1',str(ord('S')))) for r in observed)
    assert {r['tid'] for r in samples} == {int(r['tid']) for r in observed if r['stage']=='0'}
    begin,end = samples[0], samples[-1]
    results[mode] = dict(source=path.name, kernel_ring=False, manifest_sha256=digest(path/'manifest.csv'),
                         samples_sha256=digest(readings), observer_sha256=digest(path/'requests.observations.csv'),
                         tid=begin['tid'], cpu_samples=len(samples), observer_frames=len(observed)//3,
                         duration_ns=end['begin_ns']-begin['begin_ns'], first=begin, last=end,
                         voluntary=end['voluntary']-begin['voluntary'],
                         involuntary=end['involuntary']-begin['involuntary'])
assert results['scx']['manifest_sha256'] == results['linux']['manifest_sha256']
print(json.dumps(results,indent=2))
