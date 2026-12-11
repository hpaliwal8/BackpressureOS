#!/usr/bin/env python3
"""Summarize controller cadence and observed map publication time."""
import argparse
import csv
from statistics import mean
from analyze_integration import controller_tick_gaps, publication_bounds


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
    gaps = controller_tick_gaps(data)
    rate = f'{1e9/mean(gaps):.1f}/s' if gaps and sum(gaps)>0 else 'unavailable'
    print(f'{len(data)} ticks, observed tick rate {rate}')
    publications = [row for row in data if row.get('backend','bpos')=='bpos' and row.get('backend_ok','1')=='1']
    if not publications:
        print('No successful BPF map publications recorded.')
        return
    if 'map_publish_begin_ns' in data[0]:
        intervals = [publication_bounds(row) for row in publications]
        us = [(end-start)/1000 for start,end,_ in intervals]
        label = 'Map publication call'
    else:
        us = [float(row['map_update_us']) for row in publications]
        label = 'Historical map_update_us field (may include readback)'
    print(f'{label} mean={mean(us):.2f}us p95={percentile(us,.95):.2f}us '
          f'p99={percentile(us,.99):.2f}us total={sum(us):.2f}us')
    print('Controller CPU cost is printed on stderr. Include sampler cost and whole-workload impact in final profiling.')


if __name__ == '__main__':
    main()
