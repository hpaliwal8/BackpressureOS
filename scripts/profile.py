#!/usr/bin/env python3
"""Report cost of map update syscalls from bpos-controller CSV."""
import argparse
import csv
from statistics import mean


def percentile(x, q):
    x = sorted(x)
    return x[min(len(x) - 1, int((len(x)-1)*q))]


def main():
    p = argparse.ArgumentParser()
    p.add_argument('weights_csv')
    a = p.parse_args()
    with open(a.weights_csv, newline='') as f:
        data = list(csv.DictReader(f))
    if not data:
        raise SystemExit('No samples')
    us = [float(row['map_update_us']) for row in data]
    times = [int(row['time_ns']) for row in data]
    duration = (times[-1] - times[0]) / 1e9 if len(times) > 1 else 0
    print(f'Ticks: {len(us)}; observed tick rate: {(len(us)-1)/duration if duration else 0:.1f}/s')
    print(f'Map update: mean={mean(us):.2f}us p95={percentile(us,.95):.2f}us '
          f'p99={percentile(us,.99):.2f}us total={sum(us):.2f}us')
    if all(v == 0 for v in us):
        print('WARNING: dry-run. Pass --publish to controller while BPF map is pinned to measure syscalls.')
    print('Controller CPU cost is printed on stderr. Include sampler cost and whole-workload impact in final profiling.')


if __name__ == '__main__':
    main()
