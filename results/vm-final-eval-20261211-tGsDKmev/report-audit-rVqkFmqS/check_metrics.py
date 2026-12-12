"""Independent report checks. Run with Python 3.14 from this study subdirectory or the project root."""
import csv
from bisect import bisect_left, bisect_right
import hashlib
import json
import random
from collections import defaultdict
from math import isclose
from pathlib import Path
from statistics import mean, median, quantiles

STUDY = Path(__file__).resolve().parents[1]
EVAL = STUDY / 'evaluation'
WINDOW_MS = 1500
WINDOW_NS = WINDOW_MS * 1_000_000


def read_csv(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def read_json(path):
    return json.loads(path.read_bytes())


def check(actual, expected):
    if not isclose(actual, float(expected), abs_tol=1e-7, rel_tol=1e-12):
        raise ValueError((actual, expected))


def elapsed(times, boundary):
    # Integrate the cumulative number of arrivals or departures up to a boundary.
    return sum(boundary - t for t in times if t < boundary)


def run_values(spec, rate):
    directory = EVAL / 'runs' / spec['id']
    assert hashlib.sha256((directory / 'manifest.csv').read_bytes()).hexdigest() == spec['manifest_sha256']
    arrivals = read_csv(directory / 'requests.arrivals.csv')
    finishes = read_csv(directory / 'requests.completions.csv')
    n = rate * 18
    assert len(arrivals) == len(finishes) == n
    assert all(int(a['id']) == int(f['id']) == i for i, (a, f) in enumerate(zip(arrivals, finishes)))
    start = [int(a['intended_ns']) for a in arrivals]
    finish = [int(f['finished_ns']) for f in finishes]
    assert start == sorted(start) and finish == sorted(finish)
    ns = sorted(d - a for a, d in zip(start, finish))
    assert ns[0] >= 0
    latencies = [v / 1e6 for v in ns]
    key = (spec['regime'], spec['mode'])
    for i, threshold in enumerate(thresholds[key]):
        counts[key][i] += bisect_right(ns, threshold)
    cuts = [start[0] + i * 3_000_000_000 for i in range(1, 6)]
    leaders = [rate * 3 * i for i in range(1, 6)]
    assert [start[i] for i in leaders] == cuts
    assert [int(arrivals[i]['phase']) for i in leaders] == list(range(1, 6))

    def area_until(t):
        return elapsed(start, t) - elapsed(finish, t)

    areas = [area_until(t + WINDOW_NS) - area_until(t) for t in cuts]
    assert area_until(finish[-1]) == sum(finish) - sum(start)
    perc = quantiles(latencies, n=100, method='inclusive')
    values = dict(primary_area_request_ms=mean(areas) / 1e6,
                  throughput_per_s=n * 1e9 / (finish[-1] - start[0]),
                  mean_latency_ms=mean(latencies), p95_latency_ms=perc[94], p99_latency_ms=perc[98])
    saved = metrics[spec['id']]
    for key, value in values.items():
        check(value, saved[key])
    values['mean_unfinished'] = values['primary_area_request_ms'] / WINDOW_MS
    values['fraction_by_100ms'] = bisect_right(ns, 100_000_000) / n
    admitted = read_csv(directory / 'requests.admissions.csv')
    assert len(admitted) == n and all(int(a['id']) == i for i, a in enumerate(admitted))
    entered = [int(a['admitted_ns']) for a in admitted]
    assert all(a <= b <= d for a, b, d in zip(start, entered, finish))
    values['before_entry_ms'] = mean(b - a for a, b in zip(start, entered)) / 1e6
    values['inside_ms'] = mean(d - b for b, d in zip(entered, finish)) / 1e6
    check(values['before_entry_ms'] + values['inside_ms'], values['mean_latency_ms'])
    if spec['mode'] == 'full':
        delays = [entered[i] - t for i, t in zip(leaders, cuts)]
        values['mean_to_admission_ms'] = mean(delays) / 1e6
        values['late_admission_fraction'] = sum(x >= WINDOW_NS for x in delays) / 5
        for stage in (0, 2):
            events = read_csv(directory / f'requests.stage-{stage}.csv')[1:]
            assert [int(e['id']) for e in events] == leaders
            lags = [int(e['observed_ns']) - t for e, t in zip(events, cuts)]
            values[f'stage_{stage}_lag_ms'] = mean(lags) / 1e6
            values[f'stage_{stage}_late_fraction'] = sum(x >= WINDOW_NS for x in lags) / 5
    return values, n


plan = read_json(EVAL / 'plan.json')
metrics = {r['id']: r for r in read_csv(EVAL / 'analysis/run-metrics.csv')}
assert len(plan['runs']) == len(metrics) == 630
groups = defaultdict(list)
blocks = defaultdict(dict)
manifests = defaultdict(set)
grid = read_csv(EVAL / 'latency-distributions/latency-cdf-grid.csv')
thresholds = defaultdict(list)
for point in grid:
    key = (point['regime'], point['mode'])
    assert int(point['grid_index']) == len(thresholds[key])
    thresholds[key].append(float(point['latency_ns']))
counts = {key: [0] * len(values) for key, values in thresholds.items()}
requests = 0
for spec in plan['runs']:
    regime, mode, block = spec['regime'], spec['mode'], spec['block']
    values, count = run_values(spec, plan['configuration']['rates'][regime])
    requests += count
    groups[regime, mode].append(values)
    blocks[regime, mode][block] = values['primary_area_request_ms']
    manifests[regime, block].add(spec['manifest_sha256'])
assert len(manifests) == 90 and all(len(s) == 1 for s in manifests.values())
assert len(set.union(*manifests.values())) == 90
assert len(groups) == 21 and all(len(v) == 30 for v in groups.values())
assert groups.keys() == thresholds.keys()
assert all(len(t) == 300 and t == sorted(t) for t in thresholds.values())
for point in grid:
    key = point['regime'], point['mode']
    # All 30 runs of a policy at a load have the same request count.
    denominator = plan['configuration']['rates'][key[0]] * 18 * 30
    cdf = counts[key][int(point['grid_index'])] / denominator
    assert abs(cdf - float(point['mean_per_run_cdf'])) < 1e-12
    check(float(point['latency_ns']) / 1e6, point['latency_ms'])
summary = {f'{regime}/{mode}': {key: mean(r[key] for r in rows) for key in rows[0]}
           for (regime, mode), rows in groups.items()}
comparisons = {}
for row in read_csv(EVAL / 'analysis/paired-effects.csv'):
    regime, label = row['regime'], row['hypothesis']
    first, second = blocks[regime, row['treatment']], blocks[regime, row['control']]
    assert first.keys() == second.keys() == set(range(1, 31))
    # The original bootstrap samples positions in lexicographic block-ID order.
    delta = [first[i] - second[i] for i in sorted(first, key=str)]
    seed = 20261130 + int(hashlib.sha256(f'{regime}/{label}'.encode()).hexdigest()[:12], 16)
    draw = random.Random(seed).choice
    means = [sum(draw(delta) for _ in range(30)) / 30 for _ in range(20000)]
    endpoints = quantiles(means, n=40, method='inclusive')
    check(mean(delta), row['mean_difference'])
    check(endpoints[0], row['ci95_low'])
    check(endpoints[-1], row['ci95_high'])
    comparisons[f'{regime}/{label}'] = dict(mean_request_ms=mean(delta), interval=[endpoints[0], endpoints[-1]],
        positive_pairs=sum(d > 0 for d in delta), median_unfinished=median(delta)/WINDOW_MS)
assert len(comparisons) == 15


def cpu_at(points, t):
    j = bisect_left(points, (t,))
    t0, c0 = points[j - 1]
    t1, c1 = points[j]
    assert t0 <= t <= t1
    return c0 + (c1 - c0) * (t - t0) / (t1 - t0)


errors = []
share_b = []
for trial in sorted((STUDY / 'steps-confirmation').glob('trial-*')):
    samples = read_csv(trial / 'cpu_samples.csv')
    for phase in read_csv(trial / 'phases.csv'):
        if phase['kind'] != 'live':
            continue
        start = int(phase['start_ns']) + 1_000_000_000
        stop = start + 4_000_000_000
        service = []
        for stage in range(3):
            points = [((int(r['begin_ns']) + int(r['end_ns'])) / 2, int(r['cpu_ns']))
                      for r in samples if int(r['stage']) == stage]
            service.append(cpu_at(points, stop) - cpu_at(points, start))
        assert sum(service) >= 0.8 * (stop - start)
        shares = [100 * v / sum(service) for v in service]
        for label, share in zip('abc', shares):
            errors.append(abs(share - int(phase['w_' + label]) / 30))
        if phase['phase'] == 'favor_b':
            share_b.append(shares[1])
assert len(errors) == 36 and max(errors) < 5
print(json.dumps(dict(runs=len(metrics), requests=requests, windows=5*len(metrics), groups=summary,
                      verified_cdf_points=len(grid),
                      comparisons=comparisons, max_error_pp=max(errors), favored_b_percent=share_b),
                 indent=2, allow_nan=False))
