"""Verify all four conditions in every block and analyze the frozen contrasts."""
import csv
import json
from pathlib import Path
import statistics as stats
import sys

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
CAMPAIGN = OUT / 'campaign'
sys.path.insert(0, str(ROOT / 'scripts'))
from analyze_campaign import paired_bootstrap, percentile
from analyze_integration import analyze_run, frames_from_rows
from run_campaign import digest, load_checkpoint, verify_existing_attempt
from workload_manifest import frozen_cohorts, frozen_windows_match


def load(path):
    return json.loads(path.read_text())


def save(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')


def write_csv(name, records):
    with (OUT / name).open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=records[0].keys())
        writer.writeheader()
        writer.writerows(records)


def run_metrics(path, spec, checked, plan):
    completion = checked['completion']
    count = completion['secondary']['completed_requests']
    begin = completion['replay_start_ns']
    end = begin + completion['secondary']['drained_elapsed_ns']
    cohorts = frozen_cohorts(path / 'manifest.csv', plan['configuration'], 'contended')
    if count != 1890 or not frozen_windows_match(cohorts, completion):
        raise ValueError(f'{path}: missing requests or transition windows')
    receipt = load(path / 'verification.json')
    commands = [cmd for cmd in receipt['commands'] if Path(cmd[0]).name == 'bpos-benchmark']
    inside = spec['observer_read_under_lock']
    if (len(commands) != 1 or ('--observer-read-under-lock' in commands[0]) != inside
            or receipt['remaining_pins'] != [] or receipt['after']['state'] != 'disabled'
            or receipt['before']['state'] != 'disabled'
            or not receipt['cleanup_passed'] or not checked['terminal_acknowledgment_required_and_completed']):
        raise ValueError(f'{path}: observer setting, acknowledgment or cleanup mismatch')
    with (path / 'requests.observations.csv').open() as stream:
        frames = frames_from_rows(csv.DictReader(stream))
    holds, acquisitions = [], []
    for i, (_, timestamp, frame) in enumerate(frames):
        # All three rows describe the same pass. Count its duration once.
        times = {int(r['observer_lock_hold_ns']) for r in frame.values()}
        if len(times) != 1:
            raise ValueError(f'{path}: frame has inconsistent lock times')
        hold, = times
        if hold < 0 or (i + 1 < len(frames) and hold > frames[i+1][1] - timestamp):
            raise ValueError(f'{path}: lock time does not fit in observer interval')
        if begin <= timestamp < end:
            holds.append(hold / 1000)
            acquisitions.append(int(frame[0]['observation_duration_ns']) / 1000)
    if not holds or max(holds) <= 0:
        raise ValueError(f'{path}: missing lock samples')
    return {
        'id': spec['id'], 'block': spec['block'], 'placement': 'inside' if inside else 'outside',
        'mode': spec['mode'], 'manifest_sha256': spec['manifest_sha256'],
        'requests': count, 'windows': len(completion['primary']['transitions']),
        'area_request_ms': completion['primary']['mean_transition_area_request_ms'],
        'frames': len(holds), 'hold_mean_us': stats.mean(holds), 'hold_p99_us': percentile(holds, .99),
        'hold_max_us': max(holds), 'hold_total_ms': sum(holds)/1000,
        'acquisition_mean_us': stats.mean(acquisitions), 'p95_latency_ms': completion['secondary']['p95_latency_ms'],
        'compute_ms_per_request': sum(w['compute_cpu_ns'] for w in checked['observer']['worker_totals'])/1e6/count,
    }


def estimate(values):
    effect = paired_bootstrap(values, seed=2026121102, resamples=20000)
    return {'pairs': len(values), 'mean': effect['mean_difference'], 'ci95': effect['ci95'],
            'median': stats.median(values), 'lower': sum(d < 0 for d in values),
            'equal': sum(d == 0 for d in values), 'higher': sum(d > 0 for d in values)}


def main():
    plan_file = CAMPAIGN / 'plan.json'
    plan = load(plan_file)
    sha = digest(plan_file)
    if ((CAMPAIGN / 'plan.sha256').read_text().split()[0] != sha
            or digest(OUT/'protocol.md') != plan['protocol_sha256']):
        raise ValueError('plan or protocol hash mismatch')
    ids = [s['id'] for s in plan['runs']]
    records = load_checkpoint(CAMPAIGN/'campaign-status.json', sha, ids)
    if len(records) != 120 or len(records) != len(ids) or len(set(ids)) != len(ids):
        raise ValueError('incomplete 120-run study')
    rows = []
    for record, spec in zip(records, plan['runs'], strict=True):
        path = CAMPAIGN / 'runs' / spec['id']
        checked = verify_existing_attempt(path, spec, plan, record)
        # JSON receipts encode integer-valued histogram keys as strings.
        replay = json.loads(json.dumps(analyze_run(path), allow_nan=False))
        if not replay['passed'] or replay != checked:
            raise ValueError(f'{path}: offline replay differs from captured integration receipt')
        rows.append(run_metrics(path, spec, checked, plan))
    blocks = []
    for block in range(1, 31):
        runs = [r for r in rows if r['block'] == block]
        cells = {(r['placement'], r['mode']): r for r in runs}
        if len(cells) != 4 or len(runs) != 4 or len({r['manifest_sha256'] for r in runs}) != 1:
            raise ValueError(f'incomplete or unmatched block {block}')
        ic, ifull = cells['inside','cost'], cells['inside','full']
        oc, ofull = cells['outside','cost'], cells['outside','full']
        gap_inside = ifull['area_request_ms'] - ic['area_request_ms']
        gap_outside = ofull['area_request_ms'] - oc['area_request_ms']
        blocks.append({
            'block': block, 'interaction_request_ms': gap_outside - gap_inside,
            'inside_full_minus_cost_request_ms': gap_inside,
            'outside_full_minus_cost_request_ms': gap_outside,
            'full_outside_minus_inside_request_ms': ofull['area_request_ms'] - ifull['area_request_ms'],
            'cost_outside_minus_inside_request_ms': oc['area_request_ms'] - ic['area_request_ms'],
            'full_outside_minus_inside_hold_us': ofull['hold_mean_us'] - ifull['hold_mean_us'],
            'cost_outside_minus_inside_hold_us': oc['hold_mean_us'] - ic['hold_mean_us'],
        })
    effects = {key: estimate([r[key] for r in blocks]) for key in blocks[0] if key != 'block'}
    groups = {}
    for placement in ('inside','outside'):
        for mode in ('cost','full'):
            matched = [r for r in rows if r['placement'] == placement and r['mode'] == mode]
            groups[f'{placement}-{mode}'] = {
                key: stats.mean(r[key] for r in matched)
                for key in ('hold_mean_us','hold_p99_us','hold_total_ms','area_request_ms',
                            'compute_ms_per_request','acquisition_mean_us')
            }
    write_csv('run-metrics.csv', rows)
    write_csv('paired-blocks.csv', blocks)
    save(OUT/'effects.json', {'contrasts': effects, 'means_across_runs': groups,
                             'seed': 2026121102, 'resamples': 20000})
    save(OUT/'verification.json', {
        'passed': True, 'plan_sha256': sha, 'runs': len(rows), 'matched_blocks': len(blocks),
        'completed_requests': sum(r['requests'] for r in rows),
        'transition_windows': sum(r['windows'] for r in rows),
        'distinct_manifest_hashes': len({r['manifest_sha256'] for r in rows}),
        'timed_observer_frames': sum(r['frames'] for r in rows),
        'checks': ['source, binary, copied manifest and integration input hashes',
                   'offline reanalysis matches all validated integration receipts',
                   'mode, observer flag, terminal acknowledgment and clean detach',
                   'complete frozen windows and 3 matching lock entries per frame'],
        'output_sha256': {name: digest(OUT/name) for name in ('effects.json','run-metrics.csv','paired-blocks.csv')},
    })
    print(json.dumps({'verified_runs': len(rows), 'primary': effects['interaction_request_ms']}))


if __name__ == '__main__':
    main()
