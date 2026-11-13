#!/usr/bin/env python3
"""Validate finite request trace and compute latency and unfinished-work area."""
import argparse
import csv
from collections import Counter
from pathlib import Path


def percentile(v, p):
    i = (len(v) - 1) * p
    lo = int(i)
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (i - lo)


def area(jobs, start, end):
    if end <= start:
        return 0.0
    active = 0
    events = []
    for j in jobs:
        a, b = j['intended'], j['finished']
        if a <= start < b:
            active += 1
        if start < a < end:
            events.append((a, +1))
        if start < b < end:
            events.append((b, -1))
    events.sort()
    total = 0
    cursor = start
    for t, change in events:
        total += active * (t - cursor)
        cursor = t
        active += change
    total += active * (end - cursor)
    return total / 1e6  # unfinished-job * milliseconds


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('csv', type=Path)
    ap.add_argument('--phase-jobs', type=int, default=120)
    ap.add_argument('--window-ms', type=float, default=1500.)
    args = ap.parse_args()
    jobs = []
    with args.csv.open(newline='') as f:
        for row in csv.DictReader(f):
            jobs.append(dict(id=int(row['id']), phase=int(row['phase']),
                             intended=int(row['intended_ns']),
                             finished=int(row['finished_ns']),
                             latency=float(row['latency_ms']),
                             cost=sum(int(row[f'cost_{s}_ms']) for s in 'abc')))
    if not jobs:
        raise SystemExit('ERROR: no requests; cannot analyze')
    if any(j['finished'] <= j['intended'] for j in jobs):
        raise SystemExit('ERROR: unfinished request; do not report completed-only latency')
    if any(j['id'] != i for i, j in enumerate(jobs)):
        raise SystemExit('ERROR: missing or out-of-order request IDs')
    if len(set(j['cost'] for j in jobs)) != 1:
        raise SystemExit('ERROR: workload does not preserve total per-request CPU cost')
    lat = sorted(j['latency'] for j in jobs)
    first = jobs[0]['intended']
    end = max(j['finished'] for j in jobs)
    full_area = area(jobs, first, end)
    expected = sum(j['latency'] for j in jobs)
    if abs(full_area - expected) > 0.2:
        raise SystemExit('ERROR: unfinished-work area does not match total request latency')
    print(f'Requests: {len(jobs)}; cost per request: {jobs[0]["cost"]} nominal ms')
    print(f'Mean latency: {sum(lat)/len(lat):.3f}ms; p95={percentile(lat,.95):.3f}ms; '
          f'p99={percentile(lat,.99):.3f}ms')
    print(f'Full-trace unfinished area: {full_area:.2f} request*ms; '
          f'completed throughput: {len(jobs)/(end-first)*1e9:.1f} jobs/s')
    transitions = [jobs[i] for i in range(1, len(jobs)) if jobs[i]['phase'] != jobs[i-1]['phase']]
    for j in transitions:
        t0 = j['intended']
        print(f'Phase {j["phase"]} arrival transition @ job {j["id"]}: '
              f'unfinished area next {args.window_ms:.0f} ms = '
              f'{area(jobs, t0, t0 + round(args.window_ms * 1e6)):.2f} request*ms')
    print('Reminder: compare identical offered traces and transition windows across policies.')


if __name__ == '__main__':
    main()
