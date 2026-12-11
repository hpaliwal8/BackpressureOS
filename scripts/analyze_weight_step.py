#!/usr/bin/env python3
"""Recompute M1/M2 receipts from raw CSVs; optionally render a matplotlib plot."""
import argparse
from bisect import bisect_right
from collections import Counter
import csv
import json
from pathlib import Path
import re

TTL = 250_000_000
SAMPLE_INTERVAL_MS = 20
MAX_ENDPOINT_BRACKET_NS = 2 * SAMPLE_INTERVAL_MS * 1_000_000
CPU_BIN_NS = 250_000_000
TEXT = {'phase', 'state', 'kind'}
REPETITIONS = {'publication': 1, 'steps': 3}
STEP_WEIGHTS = {
    'equal_before': (1000, 1000, 1000),
    'favor_a': (1500, 750, 750),
    'favor_b': (750, 1500, 750),
    'equal_after': (1000, 1000, 1000),
    'expiry': (1500, 750, 750),
}


def read_csv(path):
    with path.open() as f:
        return [{k: v if k in TEXT else int(v) for k, v in row.items()} for row in csv.DictReader(f)]


def interpolate(points, at):
    times = [p[0] for p in points]
    i = bisect_right(times, at)
    if i == 0 or i == len(points) and at != times[-1]:
        raise ValueError('CPU samples do not bracket the requested interval')
    if i == len(points):
        return points[-1][1]
    t0, y0 = points[i-1]
    t1, y1 = points[i]
    if t1 <= t0 or y1 < y0:
        raise ValueError('CPU time or sample clock regressed')
    return y0 + (y1-y0)*(at-t0)/(t1-t0)


def percentile(values, p):
    values = sorted(values)
    if not values:
        return None
    return values[round((len(values)-1)*p)]


def vector(row):
    return [row[k] for k in ('w_a','w_b','w_c')]


def analyze_trial(out, suite, worker_cpu=1):
    pubs = read_csv(out/'publications.csv')
    events = read_csv(out/'kernel.csv')
    samples = read_csv(out/'cpu_samples.csv')
    phases = read_csv(out/'phases.csv')
    workers = read_csv(out/'workers.csv')
    if not all([pubs, events, samples, phases]) or len(workers) != 3:
        raise ValueError('missing or incomplete evidence')
    worker_ids = {w['tid']: w['stage'] for w in workers}
    if len(worker_ids) != 3 or min(worker_ids) <= 0 or set(worker_ids.values()) != {0, 1, 2}:
        raise ValueError('expected three distinct worker TIDs, one per stage')
    for sample in samples:
        if worker_ids.get(sample['tid']) != sample['stage']:
            raise ValueError(f"CPU sample TID {sample['tid']} is not registered for stage {sample['stage']}")
        if sample['begin_ns'] > sample['end_ns'] or sample['cpu_ns'] < 0:
            raise ValueError('invalid CPU sample interval or counter')
    known = {1: {'epoch':1, 'w_a':1000, 'w_b':1000, 'w_c':1000, 'updated_mono_ns':0, 'present':0, 'begin_ns':0, 'end_ns':0}}
    mismatches, violations = [], Counter()

    def require(ok, label, detail=None):
        if not ok:
            violations[label] += 1
            if len(mismatches) < 20:
                mismatches.append({'check':label, 'detail':detail})

    for p in pubs:
        require(p['epoch'] not in known, 'duplicate_epoch', p['epoch'])
        known[p['epoch']] = p
        require(p['ok'] == 1, 'publication_failed', p['epoch'])
        require(p['begin_ns'] <= p['end_ns'] <= p['readback_end_ns'], 'publication_time_order')
        require([p['readback_epoch'],p['readback_a'],p['readback_b'],p['readback_c'],p['readback_updated_ns'],p['readback_present']] ==
                [p['epoch'],*vector(p),p['updated_mono_ns'],p['present']], 'readback_tuple', p['epoch'])
    next_end = {pubs[i]['epoch']: pubs[i+1]['end_ns'] for i in range(len(pubs)-1)}
    next_end[1] = pubs[0]['end_ns']
    for e in events:
        p = known.get(e['epoch'])
        require(p is not None, 'unknown_kernel_epoch', e['epoch'])
        if p is None:
            continue
        require([*vector(e),e['updated_mono_ns'],e['present']] == [*vector(p),p['updated_mono_ns'],p['present']], 'mixed_kernel_tuple', e)
        require(p['begin_ns'] <= e['read_ns'] and e['read_begin_ns'] <= next_end.get(e['epoch'],2**64), 'publication_read_order', e)
        require(e['read_begin_ns'] <= e['read_ns'] <= e['start_ns'] <= e['stop_ns'], 'kernel_time_order', e)
        require(e['tid'] in worker_ids, 'unknown_worker', e['tid'])
        require(e['cpu'] == worker_cpu, 'wrong_kernel_cpu', e['cpu'])
        stage = e['stage']
        if e['reason'] == 1:
            reason = 1
            require(stage == 3, 'missing_stage_marker', e)
        elif stage >= 3:
            reason = 2
        elif not e['present']:
            reason = 3
        elif e['updated_mono_ns'] == 0:
            reason = 4
        elif e['read_ns'] < e['updated_mono_ns']:
            reason = 5
        elif e['read_ns']-e['updated_mono_ns'] > TTL:
            reason = 6
        elif any(w < 150 or w > 2700 for w in vector(e)) or sum(vector(e)) != 3000:
            reason = 7
        else:
            reason = 0
        weight = vector(e)[stage] if reason == 0 else 1000
        require(e['reason'] == reason and e['effective_weight'] == weight, 'effective_weight_or_reason', e)
        if stage < 3:
            require(stage == worker_ids.get(e['tid']), 'wrong_stage', e)
    log = (out/'loader.log').read_text()
    counters = re.findall(r'enqueue_callbacks=(\d+) running_callbacks=(\d+) dispatch_callbacks=(\d+) moved=(\d+) stopping_callbacks=(\d+) event_drops=(\d+) storage_failures=(\d+) bypass_running=(\d+)', log)
    require(bool(counters), 'missing_final_counters')
    counts = dict(zip(['enqueue','running','dispatch','moved','stopping','event_drops','storage_failures','bypass_running'], map(int,counters[-1]))) if counters else {}
    require(counts.get('event_drops') == 0 and counts.get('storage_failures') == 0, 'lost_kernel_evidence', counts)
    require(counts.get('stopping') == len(events), 'stopping_trace_count', {'counters':counts,'events':len(events)})
    require(counts.get('moved',0) > 0 and counts.get('enqueue',0) > 0, 'no_custom_dispatch')
    states = [json.loads(s) for s in (out/'state.jsonl').read_text().splitlines()]
    require(bool(states) and all(s['state']=='enabled' and s['ops']=='bpos' for s in states), 'attachment')
    phase_results = []
    expected_reasons = {'unpublished':3, 'alternating_stress':0, 'invalid_low':7, 'invalid_high':7,
                        'invalid_sum':7, 'zero_timestamp':4, 'future_timestamp':5, 'stale_timestamp':6,
                        'missing_registration':1, 'invalid_stage':2, 'valid_bounds':0}
    expected_names = list(expected_reasons) + ['expiry'] if suite == 'publication' else list(STEP_WEIGHTS)
    require([phase['phase'] for phase in phases] == expected_names, 'incomplete_phase_sequence')
    previous_end = 0
    for phase in phases:
        name = phase['phase']
        start, end = phase['start_ns'], phase['end_ns']
        ordered = previous_end <= start < end
        previous_end = max(previous_end, end)
        if not ordered:
            require(False, 'phase_time_order', name)
            continue
        if name not in expected_names:
            continue
        expected_weights = STEP_WEIGHTS[name] if suite == 'steps' else None
        if expected_weights is not None and tuple(vector(phase)) != expected_weights:
            require(False, 'wrong_phase_weights', {'phase':name, 'expected':expected_weights})
            continue
        step = suite == 'steps' and name != 'expiry'
        lo = start + (1_000_000_000 if step else 100_000_000)
        measurement_end = start + 5_000_000_000
        hi = min(end, measurement_end)
        selected = [e for e in events if lo <= e['read_ns'] and e['stop_ns'] <= hi]
        selected_samples = [s for s in samples if lo <= s['begin_ns'] <= hi]
        require(len(selected) > 0 and len(selected_samples) > 0, 'empty_phase', name)
        require(all(s['phase'] == name for s in selected_samples), 'wrong_sample_phase', name)
        require(all(s['state']=='R' and s['processor']==worker_cpu and s['policy']==7 for s in selected_samples), 'not_runnable_or_enrolled', name)
        require(all(e['runnable']==1 for e in selected), 'blocked_worker', name)
        result = {'phase':name, 'actual_duration_s':(end-start)/1e9,
                  'kernel_reads':len(selected), 'reasons':dict(Counter(e['reason'] for e in selected))}
        if name == 'expiry':
            expiry_publications = [p for p in pubs if p['phase'] == name]
            if len(expiry_publications) != 1:
                require(False, 'expiry_publication_count', len(expiry_publications))
                phase_results.append(result)
                continue
            last_pub, = expiry_publications
            require(start <= last_pub['begin_ns'] <= last_pub['end_ns'] <= end, 'expiry_publication_time')
            if expected_weights is not None:
                require(tuple(vector(last_pub)) == expected_weights, 'wrong_expiry_weights')
            expiry_epoch = last_pub['epoch']
            deadline = last_pub['updated_mono_ns'] + TTL
            after = [e for e in selected if e['read_ns'] > deadline]
            before = [e for e in events if e['epoch'] == expiry_epoch and last_pub['end_ns'] <= e['read_ns'] <= deadline]
            require(bool(before) and all(e['reason']==0 for e in before), 'expiry_no_live_prefix')
            require(bool(after) and all(e['epoch'] == expiry_epoch and e['reason'] == 6
                                        and e['effective_weight'] == 1000 for e in after), 'expiry_not_equal')
            first = min((e['read_ns'] for e in after), default=None)
            result['first_stale_read_age_ms'] = (first-last_pub['updated_mono_ns'])/1e6 if first else None
            result['stale_reads_by_stage'] = dict(Counter(e['stage'] for e in after))
            require(set(e['stage'] for e in after)=={0,1,2}, 'expiry_missing_stage')
        elif suite == 'publication':
            require(all(e['reason']==expected_reasons[name] for e in selected), 'phase_fallback_reason', name)
            if name == 'alternating_stress':
                observed = Counter((e['stage'],tuple(vector(e))) for e in selected)
                for stage in range(3):
                    for weights in [(2100,600,300),(300,1800,900)]:
                        require(observed[(stage,weights)] >= 20, 'insufficient_stress_reads', [stage,weights])
                writes = len([p for p in pubs if p['phase']==name])
                require(writes >= 1000, 'insufficient_stress_writes', writes)
                result.update(publications=writes, observed_vectors=[{'stage':s, 'weights':w, 'reads':n} for (s,w),n in sorted(observed.items())])
        elif hi < measurement_end:
            require(False, 'short_step_phase', name)
        else:
            cpu = []
            outer_intervals = []
            measured_service = 0
            inside_service = 0
            for stage in range(3):
                stage_samples = [s for s in samples if s['stage']==stage]
                points = [((s['begin_ns']+s['end_ns'])/2,s['cpu_ns']) for s in stage_samples]
                require(all(t1>t0 and y1>=y0 for (t0,y0),(t1,y1) in zip(points,points[1:])), 'cpu_clock_regressed')
                # Each counter was read somewhere in [begin_ns, end_ns]. The
                # union of the three enclosing intervals has at most one CPU.
                before = [s for s in stage_samples if s['end_ns'] <= lo]
                after = [s for s in stage_samples if hi <= s['begin_ns']]
                inside = [s for s in stage_samples if lo <= s['begin_ns'] and s['end_ns'] <= hi]
                if not before or not after or len(inside) < 2:
                    require(False, 'insufficient_stage_cpu_samples', {'phase':name, 'stage':stage})
                    continue
                first, last = before[-1], after[0]
                # Only the two endpoints are interpolated. Each must be bounded
                # by actual CPU-clock reads within two nominal sample periods.
                max_gap = max(inside[0]['end_ns'] - first['begin_ns'],
                              last['end_ns'] - inside[-1]['begin_ns'])
                if max_gap > MAX_ENDPOINT_BRACKET_NS:
                    require(False, 'stage_cpu_sample_gap', {'phase':name, 'stage':stage, 'gap_ns':max_gap})
                    continue
                interior_gap = max(b['end_ns'] - a['begin_ns'] for a,b in zip(inside,inside[1:]))
                if interior_gap > CPU_BIN_NS:
                    require(False, 'stage_cpu_sample_gap', {'phase':name, 'stage':stage, 'gap_ns':interior_gap})
                    continue
                cpu.append(interpolate(points, hi)-interpolate(points, lo))
                outer_intervals.append((first['begin_ns'], last['end_ns']))
                measured_service += last['cpu_ns'] - first['cpu_ns']
                inside_service += inside[-1]['cpu_ns'] - inside[0]['cpu_ns']
            if len(cpu) != 3:
                phase_results.append(result)
                continue
            capacity = max(b for _,b in outer_intervals) - min(a for a,_ in outer_intervals)
            require(measured_service <= capacity and inside_service <= hi-lo, 'single_cpu_capacity_exceeded',
                    {'phase':name,'bracket_service_ns':measured_service,'bracket_capacity_ns':capacity,
                     'inside_service_ns':inside_service,'settled_capacity_ns':hi-lo})
            if sum(cpu) <= 0:
                require(False, 'insufficient_cpu_service', name)
                phase_results.append(result)
                continue
            shares = [v/sum(cpu) for v in cpu]
            target = [v/3000 for v in expected_weights]
            errors = [100*(v-t) for v,t in zip(shares,target)]
            utilization = sum(cpu)/(hi-lo)
            require(all(abs(e) <= 5 for e in errors), 'share_tolerance', {'phase':name,'error_pp':errors})
            require(utilization >= .80, 'insufficient_cpu_service', {'phase':name,'utilization':utilization})
            require(all(e['reason'] == 0 and tuple(vector(e)) == expected_weights
                        and known.get(e['epoch'], {}).get('phase') == name for e in selected),
                    'wrong_settled_weights', name)
            if name in ('favor_a','favor_b'):
                favored = 0 if name=='favor_a' else 1
                require(all(shares[favored]>shares[s] for s in range(3) if s!=favored), 'wrong_response_direction', name)
            result.update(interval_ns=[lo,hi],cpu_ns=cpu,shares=shares,expected_shares=target,error_pp=errors,
                          cpu_utilization=utilization,bracket_service_ns=measured_service,bracket_capacity_ns=capacity)
        phase_results.append(result)
    paths = {}
    for value, label in [(1,'custom_enqueue'),(0,'without_custom_enqueue')]:
        subset = [e for e in events if e['custom_enqueue']==value]
        paths[label] = {'runs':len(subset),'actual_run_ms':sum(e['stop_ns']-e['start_ns'] for e in subset)/1e6,
                        'assigned_slice_ns':dict(Counter(e['slice_ns'] for e in subset)),
                        'run_duration_us_p50':percentile([(e['stop_ns']-e['start_ns'])/1e3 for e in subset], .5),
                        'run_duration_us_p99':percentile([(e['stop_ns']-e['start_ns'])/1e3 for e in subset], .99)}
    updates = [(p['end_ns']-p['begin_ns'])/1e3 for p in pubs]
    return {'passed':not violations, 'violations':dict(violations), 'first_violations':mismatches,
            'publication_count':len(pubs),'kernel_event_count':len(events),'counters':counts,
            'publication_update_us':{'p50':percentile(updates,.5),'p99':percentile(updates,.99),'max':max(updates)},
            'phases':phase_results,'dispatch_paths':paths,
            'limitations':['VM-only mechanism test with diagnostics enabled.',
                          'CPU service interpolated between POSIX thread CPU clock samples (~20 ms).',
                          'Publication expiry evaluated on running callbacks; no timer-driven weight replacement.',
                          'No pipeline performance or observation-freshness result.']}


def plot_run(trials, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, axes = plt.subplots(len(trials),1,figsize=(10,3.2*len(trials)), squeeze=False, constrained_layout=True)
    colors = ['#2266aa','#c45522','#27804d']
    for ax, trial in zip(axes[:,0],trials):
        samples, phases = read_csv(trial/'cpu_samples.csv'), read_csv(trial/'phases.csv')
        start, end = phases[0]['start_ns'], phases[-1]['end_ns']
        points = [[((s['begin_ns']+s['end_ns'])/2,s['cpu_ns']) for s in samples if s['stage']==stage] for stage in range(3)]
        centers, shares = [], [[],[],[]]
        left = start+100_000_000
        while left+CPU_BIN_NS < end-SAMPLE_INTERVAL_MS*1_000_000:
            cpu = [interpolate(p,left+CPU_BIN_NS)-interpolate(p,left) for p in points]
            centers.append((left+CPU_BIN_NS/2-start)/1e9)
            for stage in range(3): shares[stage].append(100*cpu[stage]/sum(cpu))
            left += CPU_BIN_NS
        for stage in range(3):
            ax.plot(centers,shares[stage],color=colors[stage],label='ABC'[stage],linewidth=1.3)
        for phase in phases:
            x0,x1 = (phase['start_ns']-start)/1e9,(phase['end_ns']-start)/1e9
            exclusion = .1 if phase['phase']=='expiry' else 1
            ax.axvspan(x0,min(x0+exclusion,x1),color='gray',alpha=.10)
            ax.axvline(x0,color='gray',linewidth=.6)
            ax.text((x0+x1)/2,64,phase['phase'].replace('_',' '),ha='center',fontsize=8)
            if phase['phase']!='expiry':
                for stage,w in enumerate(vector(phase)):
                    ax.hlines(w/30,x0,x1,colors=colors[stage],linestyles='dashed',linewidth=.8)
            else:
                for stage,w in enumerate(vector(phase)):
                    ax.hlines(w/30,x0,x0+.25,colors=colors[stage],linestyles='dashed',linewidth=.8)
                    ax.hlines(100/3,x0+.25,x1,colors=colors[stage],linestyles='dashed',linewidth=.8)
        ax.set(xlabel='Elapsed guest monotonic time (s)',ylabel='Share of worker CPU service (%)',ylim=(0,70),title=trial.name)
        ax.grid(alpha=.15)
        ax.legend(loc='lower right',ncol=3)
    fig.suptitle('BackpressureOS weight steps: 250 ms CPU-time bins; dashed = target; gray = settling exclusion')
    fig.savefig(output,dpi=160)
    plt.close(fig)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('run',type=Path)
    p.add_argument('--plot',type=Path)
    args = p.parse_args()
    protocol = json.loads((args.run/'protocol.json').read_text())
    suite = protocol.get('suite')
    repetitions = protocol.get('repetitions')
    if type(repetitions) is not int or repetitions != REPETITIONS.get(suite):
        p.error('invalid suite or repetition count in protocol.json')
    expected = [f'trial-{rep:02}' for rep in range(1, repetitions + 1)]
    trials = sorted(args.run.glob('trial-*'))
    if [trial.name for trial in trials] != expected or any(not trial.is_dir() for trial in trials):
        p.error(f'{suite} requires these trial directories: {", ".join(expected)}')
    result = {trial.name: analyze_trial(trial, suite, protocol['worker_cpu']) for trial in trials}
    print(json.dumps(result,indent=2))
    if args.plot:
        plot_run(trials, args.plot)
    return 0 if all(t['passed'] for t in result.values()) else 1


if __name__ == '__main__':
    raise SystemExit(main())
