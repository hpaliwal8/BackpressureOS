"""Independent offline verification of evaluation-003. No project analyzer imports.

Run with python3 audit_campaign.py NEW_OUTPUT.json. All arithmetic for integrated
backlog uses integer nanoseconds. Only displayed metrics and intervals use floats.
"""
from bisect import bisect_left
from collections import Counter
import csv
import gzip
import hashlib
from itertools import accumulate
import json
import math
from pathlib import Path
import random
import statistics
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CAMPAIGN = ROOT / 'results/m5-evaluation-003'
REFERENCE = ROOT / 'results/review-regressions-20261204-rLURLk1v/archived-evaluation-recheck.json'
RATES = {'quiet':40, 'contended':105, 'queue_building':160}
CONTRASTS = {'H1':('cost','static'), 'H2_cost':('full','cost'), 'H2_frozen':('full','frozen'),
             'mechanism':('equal','linux'), 'H3':('full','nice')}
NS = 1_000_000_000
WINDOW = 1_500_000_000


def sha(data):
    return hashlib.sha256(data).hexdigest()


def table(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def integral(timestamps):
    """Integral from minus infinity of the cumulative number of events."""
    ordered = sorted(timestamps)
    prefix = list(accumulate(ordered, initial=0))

    def at(t):
        count = bisect_left(ordered, t)
        return t * count - prefix[count]

    return at


def close(observed, expected):
    if not math.isclose(observed, expected, rel_tol=1e-12, abs_tol=1e-7):
        raise ValueError(f'{observed!r} differs from {expected!r}')


def per_run(spec, receipt, frozen_manifests, age_violations):
    run = CAMPAIGN / 'runs' / spec['id']
    saved = json.loads((run / 'analysis.json').read_bytes())
    for file in ('manifest.csv','requests.arrivals.csv','requests.completions.csv','weights.csv'):
        assert sha((run / file).read_bytes()) == receipt['input_sha256'][file]
    manifest_hash = sha((run / 'manifest.csv').read_bytes())
    assert manifest_hash == spec['manifest_sha256'] == frozen_manifests[spec['manifest']]
    assert saved['input_sha256']['manifest'] == manifest_hash
    for label in ('arrivals','completions'):
        assert saved['input_sha256'][label] == receipt['input_sha256'][f'requests.{label}.csv']
    rate = RATES[spec['regime']]
    count = 18 * rate
    manifest = table(run / 'manifest.csv')
    arrivals = table(run / 'requests.arrivals.csv')
    completions = table(run / 'requests.completions.csv')
    assert len(manifest) == len(arrivals) == len(completions) == count
    finished = {int(row['id']):int(row['finished_ns']) for row in completions}
    assert sorted(finished) == list(range(count))
    intended = [int(row['intended_ns']) for row in arrivals]
    start = intended[0]
    for request, (m, a) in enumerate(zip(manifest, arrivals)):
        phase, index = divmod(request, 3 * rate)
        assert int(m['id']) == int(a['id']) == request
        assert int(m['phase']) == int(a['phase']) == phase
        expected = ((2,3,4), (4,2,3), (3,4,2))[phase % 3]
        for stage, units in zip('abc', expected):
            field = 'iterations_' + stage
            assert int(m[field]) == int(a[field]) == 400_000 * units
        offset = int(m['offset_ns'])
        assert intended[request] - start == offset and finished[request] >= intended[request]
        nominal = phase * 3 * NS + index * NS // rate
        assert abs(offset - nominal) <= (NS // (10*rate) if index else 0)
    assert all(a < b for a, b in zip(intended, intended[1:]))
    accumulated_offers = integral(intended)
    accumulated_finishes = integral(finished.values())

    def backlog_integral(t):
        return accumulated_offers(t) - accumulated_finishes(t)

    transitions = saved['primary']['transitions']
    assert len(transitions) == 5
    areas = []
    for phase, reported in enumerate(transitions, 1):
        lo = start + phase * 3 * NS
        hi = lo + WINDOW
        area = backlog_integral(hi) - backlog_integral(lo)
        assert [lo,hi,area] == [reported['start_ns'],reported['end_ns'],reported['area_request_ns']]
        areas.append(area)
    area_ns = sum(areas)
    primary = area_ns / (5 * 1e6)
    assert area_ns == saved['primary']['sum_transition_area_request_ns']
    for value in (receipt['primary'], saved['primary']['mean_transition_area_request_ms']):
        close(primary, value)
    last = max(finished.values())
    full = backlog_integral(last) - backlog_integral(start)
    lifetimes = [finished[i]-offer for i,offer in enumerate(intended)]
    assert full == sum(lifetimes)
    quantiles = statistics.quantiles(lifetimes, n=100, method='inclusive')
    for secondary in (saved['secondary'],receipt['secondary']):
        assert full == secondary['sum_latency_ns'] == secondary['full_area_request_ns']
        assert count == secondary['completed_requests'] and last-start == secondary['drained_elapsed_ns']
        for value, key in [(quantiles[94]/1e6,'p95_latency_ms'), (quantiles[98]/1e6,'p99_latency_ms'),
                           (full/(count*1e6),'mean_latency_ms'), (count*NS/(last-start),'completed_throughput_per_s')]:
            close(value, secondary[key])
    with (run / 'weights.csv').open() as stream:
        for row in csv.DictReader(stream):
            if row['health'] == 'healthy':
                age = int(row['update_begin_ns']) - int(row['observed_mono_ns'])
                if not 0 <= age <= 250_000_000:
                    age_violations.append(dict(run=spec['id'],epoch=int(row['epoch']),age_ns=age))
    return primary, count


def effects(regime, hypothesis, values, unusable, published):
    treatment, control = CONTRASTS[hypothesis]
    assert (published['treatment'],published['control']) == (treatment,control)
    rows = []
    # Match the published ordering of the blocks to replay the recorded RNG.
    for block in sorted(range(1,31), key=str):
        a_id = f'b{block:02d}-{regime}-{treatment}'
        b_id = f'b{block:02d}-{regime}-{control}'
        if a_id in unusable or b_id in unusable:
            assert published['status'] == 'blocked' and published['estimate'] is None
            assert published['percent_estimate'] is None
            return {'regime':regime,'contrast':hypothesis,'status':'blocked'}
        a, b = values[a_id], values[b_id]
        rows.append((str(block), a_id, b_id, a-b, 100*(a-b)/b))
    assert published['status'] == 'complete' and len(published['pairs']) == len(rows) == 30
    for (block, a, b, d, p), item in zip(rows,published['pairs']):
        assert (block,a,b) == (item['block'],item['treatment_run'],item['control_run'])
        close(d, item['difference'])
        close(p, item['percent_difference'])
    seed = 20261130 + int(sha(f'{regime}/{hypothesis}'.encode())[:12],16)
    rng = random.Random(seed)
    absolute = [r[3] for r in rows]
    percent = [r[4] for r in rows]
    distributions = ([], [])
    for _ in range(20_000):
        sample = [rng.choice(range(30)) for _ in range(30)]
        for values_, dist in zip((absolute,percent), distributions):
            dist.append(statistics.fmean(values_[i] for i in sample))
    result = {'regime':regime,'contrast':hypothesis,'n_pairs':30,'status':'complete'}
    for vals, dist, key in zip((absolute,percent),distributions,('estimate','percent_estimate')):
        cuts = statistics.quantiles(dist, n=40, method='inclusive')
        point, ci = statistics.fmean(vals), [cuts[0],cuts[-1]]
        ref = published[key]
        assert (ref['seed'],ref['resamples']) == (seed,20_000)
        close(point,ref['mean_difference'])
        for actual, expected in zip(ci,ref['ci95']):
            close(actual,expected)
        result[key] = {'mean':point, 'ci95':ci}
    return result


def main():
    audit_ref = json.loads(REFERENCE.read_bytes())
    analysis = gzip.decompress((HERE / 'current-analysis.json.gz').read_bytes())
    assert sha(analysis) == audit_ref['full_reanalysis_sha256']
    reference = json.loads(analysis)
    assert sha((CAMPAIGN / 'plan.json').read_bytes()) == reference['plan_sha256'] == audit_ref['plan_sha256']
    for file, digest in reference['analysis_source_sha256'].items():
        assert sha((ROOT / 'scripts' / file).read_bytes()) == digest
    plan = json.loads((CAMPAIGN / 'plan.json').read_bytes())
    config = plan['configuration']
    assert (config['rates'],config['phase_seconds'],config['phases'],config['ops_per_ms'],config['window_ns']) == (RATES,3,6,400_000,WINDOW)
    records = {r['id']:r for r in reference['runs']}
    manifests = {s['manifest']:sha((CAMPAIGN / s['manifest']).read_bytes()) for s in plan['runs'] if (CAMPAIGN/s['manifest']).is_file()}
    groups = {}
    violations = []
    values = {}
    total_jobs = 0
    for spec in plan['runs']:
        primary, jobs = per_run(spec, records[spec['id']], manifests, violations)
        groups.setdefault((spec['block'],spec['regime']), []).append((spec['mode'],spec['manifest_sha256']))
        assert spec['id'] not in values
        values[spec['id']] = primary
        total_jobs += jobs
    expected_modes = {'linux','equal','nice','static','cost','frozen','full'}
    assert len(values) == len(records) == 630 and len(groups) == len(manifests) == 90
    for group in groups.values():
        assert len(group) == 7 and {mode for mode,_ in group} == expected_modes
        assert len({digest for _,digest in group}) == 1
    unusable = {row['run'] for row in violations}
    assert unusable == {r['id'] for r in records.values() if not r['usable']}
    comparisons = {(r['regime'],r['hypothesis']):r for r in reference['comparisons']}
    assert len(comparisons) == 15
    estimates = [effects(regime, hypothesis, values, unusable, comparisons[regime,hypothesis])
                 for regime in RATES for hypothesis in CONTRASTS]
    available = [r for r in estimates if r['status'] == 'complete']
    summary = {'reference_sha256':sha(analysis),'plan_sha256':reference['plan_sha256'],
               'runs':len(values),'requests':total_jobs,'transition_windows':5*len(values),
               'matched_block_regime_manifests':len(groups),'integer_window_area_mismatches':0,
               'per_run_latency_or_throughput_mismatches':0,'source_hashes_match_reference':True,
               'raw_run_inputs_hash_verified':['manifest.csv','requests.arrivals.csv','requests.completions.csv','weights.csv'],
               'actuation_age_violations':violations,'usable_runs':len(values)-len(unusable),
               'comparison_counts':dict(Counter(r['status'] for r in estimates)),
               'complete_comparisons_with_zero_in_both_intervals':sum(all(
                   r[k]['ci95'][0] <= 0 <= r[k]['ci95'][1] for k in ('estimate','percent_estimate')) for r in available),
               'whole_block_pairs_recomputed':sum(r['n_pairs'] for r in available),'comparisons':estimates}
    with Path(sys.argv[1]).open('x') as out:
        json.dump(summary,out,indent=2)
        out.write('\n')
    print({k:v for k,v in summary.items() if k != 'comparisons'})


if __name__ == '__main__':
    main()
