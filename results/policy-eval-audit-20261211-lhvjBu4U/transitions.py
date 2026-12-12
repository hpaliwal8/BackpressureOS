"""Count actual scored bottleneck transitions and replay equal-direction sensitivity."""
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import statistics
import sys

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
STUDY = OUT.parent/'vm-reevaluation-20261210-RpyVrITt'
sys.path.insert(0,str(ROOT/'scripts'))
from analyze_campaign import COMPARISONS, paired_bootstrap

def digest(data):
    return hashlib.sha256(data).hexdigest()

def read_study(role):
    directory = STUDY/role
    raw = (directory/'plan.json').read_bytes()
    plan = json.loads(raw)
    status = json.loads((directory/'campaign-status.json').read_text())
    assert status['complete'] and status['plan_sha256'] == digest(raw)
    manifests, histogram, rows, provenance = {}, Counter(), {}, {}
    for spec, record in zip(plan['runs'],status['records'],strict=True):
        run = spec['id']
        assert record['passed'] and record['id'] == run
        if spec['manifest'] not in manifests:
            path = directory/spec['manifest']
            assert digest(path.read_bytes()) == spec['manifest_sha256']
            stages = {}
            with path.open() as stream:
                for r in csv.DictReader(stream):
                    phase = int(r['phase'])
                    costs = [int(r['iterations_'+s]) for s in 'abc']
                    stage = 'ABC'[costs.index(max(costs))]
                    assert stages.setdefault(phase,stage) == stage
            manifests[spec['manifest']] = stages
        stages = manifests[spec['manifest']]
        data = (directory/'runs'/run/'integration.json').read_bytes()
        assert digest(data) == record['integration_sha256']
        primary = json.loads(data)['completion']['primary']
        groups = defaultdict(list)
        for w in primary['transitions']:
            i = w['phase']
            direction = stages[i-1]+'->'+stages[i]
            groups[direction].append(w['area_request_ns']/1e6)
            histogram[direction] += 1
        score = statistics.mean(x for group in groups.values() for x in group)
        assert abs(score-primary['mean_transition_area_request_ms']) < 1e-7
        rows[run] = {'original':score, 'by_direction':{k:statistics.mean(v) for k,v in groups.items()}}
        provenance[run] = record['integration_sha256']
    return plan,rows,dict(histogram),provenance

result = {'counts':{},'receipt_sha256':{},'sensitivity':[]}
for role in ('calibration', 'pilot', 'evaluation'):
    plan,rows,counts,hashes = read_study(role)
    result['counts'][role] = counts
    result['receipt_sha256'][role] = hashes
lookup = {(s['regime'],str(s['block']),s['mode']):rows[s['id']] for s in plan['runs']}
with (STUDY/'evaluation/analysis/paired-effects.csv').open() as f:
    saved = {(r['regime'],r['hypothesis']):r for r in csv.DictReader(f)}
for regime in plan['configuration']['rates']:
    for hypothesis,treatment,control in COMPARISONS:
        deltas, directions = [],defaultdict(list)
        balanced = []
        for block in sorted({b for r,b,m in lookup if r==regime}):
            a,b = lookup[regime,block,treatment],lookup[regime,block,control]
            deltas.append(a['original']-b['original'])
            ds = [a['by_direction'][k]-b['by_direction'][k] for k in ('C->A','A->B','B->C')]
            balanced.append(statistics.mean(ds))
            for k,d in zip(('C->A','A->B','B->C'), ds):
                directions[k].append(d)
        seed = 20261130+int(digest(f'{regime}/{hypothesis}'.encode())[:12],16)
        old = paired_bootstrap(deltas,seed,20000)
        ref = saved[regime,hypothesis]
        assert all(abs(x-float(ref[k])) < 1e-6 for x,k in zip([old['mean_difference'],*old['ci95']],
                   ('mean_difference','ci95_low','ci95_high')))
        new = paired_bootstrap(balanced,seed,20000)
        result['sensitivity'].append({'regime':regime,'comparison':hypothesis,
            'by_direction_mean_request_ms':{k:statistics.mean(v) for k,v in directions.items()},
            'original_mean_request_ms':old['mean_difference'],'original_ci95':old['ci95'],
            'equal_direction_mean_request_ms':new['mean_difference'],'equal_direction_ci95':new['ci95']})
print(json.dumps(result,indent=2))
