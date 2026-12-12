#!/usr/bin/env python3
"""Explain a completed 630-run campaign without new effects or bootstrap estimates.

Requires the exact frozen plan and its complete campaign analysis. Every planned
run is retained. Group means/SDs describe whole-run diagnostics, not independent
requests, samples, or transitions. Existing output directories are refused.
"""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys

from analyze_integration import controller_tick_gaps, controller_tick_ns, stage_event_matches
from analyze_pipeline import sweep_occupancy_ns
from workload_manifest import DEFAULT_WINDOW_NS

MODES = ('linux','equal','static','cost','frozen','full','nice')
REGIMES = ('quiet','contended','queue_building')
EXPECTED_RUNS = 630
IDENTITY = ('id','block','regime','mode')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read_rows(path):
    with path.open(newline='') as stream:
        reader=csv.DictReader(stream,strict=True)
        rows=list(reader)
    if not reader.fieldnames or len(set(reader.fieldnames))!=len(reader.fieldnames):
        raise ValueError(f'invalid CSV header: {path}')
    if any(None in row or None in row.values() for row in rows):
        raise ValueError(f'incomplete CSV row: {path}')
    return rows


def require_complete(source,plan):
    """Validate the full matrix before opening any per-run inputs."""
    if (source.get('schema')!='bpos-campaign-analysis-v1' or source.get('role')!='evaluation'
            or source.get('complete') is not True or source.get('issues') or source.get('failures')
            or source.get('planned_runs')!=EXPECTED_RUNS or source.get('usable_runs')!=EXPECTED_RUNS):
        raise ValueError('a complete, issue-free 630-run evaluation analysis is required')
    config=plan.get('configuration',{})
    if (plan.get('role')!='evaluation' or config.get('blocks')!=30 or set(config.get('rates',{}))!=set(REGIMES)
            or source.get('configuration')!=config):
        raise ValueError('expected the unchanged 30-block, three-regime design')
    specs,records=plan.get('runs',[]),source.get('runs',[])
    if len(specs)!=EXPECTED_RUNS or len(records)!=EXPECTED_RUNS:
        raise ValueError('every one of the 630 planned records must be present')
    required={(regime,block,mode) for regime in REGIMES for block in range(1,31) for mode in MODES}
    actual=Counter((spec['regime'],spec['block'],spec['mode']) for spec in specs)
    if set(actual)!=required or any(count!=1 for count in actual.values()):
        raise ValueError('planned matrix has missing, duplicate, or unexpected conditions')
    if len({spec['id'] for spec in specs})!=EXPECTED_RUNS:
        raise ValueError('run IDs must be unique')
    for spec,record in zip(specs,records):
        if (any(spec[key]!=record.get(key) for key in IDENTITY)
                or record.get('usable') is not True or record.get('issues')
                or record.get('integration',{}).get('passed') is not True):
            raise ValueError('analysis records differ from planned order or contain unusable runs')


def timing_summary(values, *, signed=False):
    """Within-run descriptive timing only; never a confidence interval."""
    if not values:
        return {'n':0,'mean':None,'p99':None,'max':None}
    if any(not math.isfinite(value) or (value<0 and not signed) for value in values):
        raise ValueError('invalid timing value')
    values=sorted(values);position=(len(values)-1)*.99
    low=int(position);high=min(low+1,len(values)-1)
    return {'n':len(values),'mean':statistics.mean(values),
            'p99':values[low]+(values[high]-values[low])*(position-low),'max':values[-1]}


def extra_dwell(observations,begin,end,capacity):
    """Same clipped zero-order hold as saved integration; report health coverage."""
    groups=defaultdict(dict)
    for row in observations:
        key=(int(row['run_id']),int(row['time_ns']));stage=int(row['stage'])
        if stage not in range(3) or stage in groups[key]:
            raise ValueError('invalid observation frame')
        groups[key][stage]=row
    if not groups or len({key[0] for key in groups})!=1 or any(set(frame)!={0,1,2} for frame in groups.values()):
        raise ValueError('one source and complete observation frames required')
    frames=sorted(groups.items(),key=lambda item:item[0][1])
    area=[0]*3;sleep=[0]*3;full_sleep=[0]*3;covered=unhealthy=0
    for ((_,start),frame),((_,stop),_) in zip(frames,frames[1:]):
        duration=max(0,min(end,stop)-max(begin,start))
        covered+=duration
        if any(int(row['healthy'])!=1 for row in frame.values()):unhealthy+=duration
        for stage,row in frame.items():
            area[stage]+=int(row['queued'])*duration
            if int(row['worker_state'])==3 and int(row['os_state']) in (ord('S'),ord('D')):
                sleep[stage]+=duration
                if stage<2 and int(frame[stage+1]['queued'])>=capacity and int(row['held'])==1:
                    full_sleep[stage]+=duration
    return {'covered_ns':covered,'unhealthy_ns':unhealthy,'queue_area_request_ns':area,
            'output_path_sleep_ns':sleep,'output_full_downstream_sleep_ns':full_sleep}


def stage_cohort_lags(identity, stage, events, offered, finished, window_ends):
    if [int(event['phase']) for event in events] != list(offered):
        raise ValueError('incomplete stage cohort sequence')
    lags = []
    for event in events:
        phase, observed = int(event['phase']), int(event['observed_ns'])
        leader = offered[phase]
        if not stage_event_matches(event, stage, leader, finished):
            raise ValueError('stage cohort observation differs from offered trace')
        intended = int(leader['intended_ns'])
        end = window_ends.get(phase)  # The initial cohort is unscored.
        lags.append({**identity, 'stage':stage, 'phase':phase, 'request_id':int(leader['id']),
                     'offered_ns':intended, 'observed_ns':observed, 'lag_ms':(observed-intended)/1e6,
                     'window_end_ns':end, 'stage_started_in_window':observed < end if end is not None else None,
                     'window_time_after_stage_start_ns':max(0, end-observed) if end is not None else None})
    return lags


def summarize_run(record,run,capacity,phase_count):
    """Use immutable integration summaries, with raw timing/state corroboration."""
    expected=record['input_sha256']
    if not isinstance(expected,dict) or not expected:
        raise ValueError(f'{record["id"]}: missing source-analysis input hashes')
    hashes={}
    for name,value in expected.items():
        if Path(name).is_absolute() or '..' in Path(name).parts:
            raise ValueError('input hash names must be run-relative')
        hashes[name]=digest(run/name)
        if hashes[name]!=value:
            raise ValueError(f'{record["id"]}: changed input {name}')
    hashes['integration.json']=digest(run/'integration.json')
    saved=json.loads((run/'integration.json').read_text())
    if saved.get('passed') is not True:
        raise ValueError('saved integration receipt is not passing')
    integration=record['integration'];observer=integration['observer']
    # A newer validator may qualify the same immutable inputs with extra checks.
    # Compare the actual accounting used here across the two receipts.
    for field in ('observer','controller_accounting','observer_accounting',
                  'backend_update_us','controller_tick_gap_ms','nice_lifecycle_skips'):
        if saved.get(field)!=integration.get(field):
            raise ValueError(f'{record["id"]}: saved {field} differs from final campaign analysis')
    if saved['completion']['secondary']!=record['secondary']:
        raise ValueError('saved completion accounting differs from final analysis')
    for name,value in saved['input_sha256'].items():
        if expected.get(name)!=value:
            raise ValueError('saved integration inputs differ from final analysis hashes')
    needed={'requests.observations.csv','weights.csv','requests.arrivals.csv','requests.completions.csv',
            *[f'requests.stage-{stage}.csv' for stage in range(3)]}
    if not needed<=expected.keys():
        raise ValueError('raw diagnostic input hashes are incomplete')
    begin,end=observer['interval_ns'];span=end-begin
    if span<=0:raise ValueError('positive completed workload span required')
    completed=record['secondary']['completed_requests']
    if type(completed) is not int or completed<=0:raise ValueError('positive completion count required')
    observations=read_rows(run/'requests.observations.csv')
    extra=extra_dwell(observations,begin,end,capacity)
    covered=observer['sampled_interval_covered_ns']
    if covered<=0 or covered!=extra['covered_ns']:
        raise ValueError('saved and raw observation dwell coverage disagree')
    identity={key:record[key] for key in IDENTITY}
    row=dict(identity)
    row.update(completed_requests=completed,work_interval_s=span/1e9,
               observation_coverage_fraction=covered/span,
               unhealthy_sampled_dwell_fraction=extra['unhealthy_ns']/covered,
               sampled_two_or_more_runnable_fraction=observer['sampled_two_or_more_runnable_fraction'],
               sampled_two_or_more_runnable_s=observer['sampled_two_or_more_runnable_fraction']*covered/1e9,
               observation_gap_p99_ms=observer['observation_gap_ms']['p99'],
               observation_gap_max_ms=observer['observation_gap_ms']['max'],
               controller_cpu_ms=integration['controller_accounting']['cpu_ms'],
               controller_cpu_us_per_completed_request=integration['controller_accounting']['cpu_ms']*1000/completed,
               observer_cpu_ms=(integration.get('observer_accounting') or {}).get('cpu_ms'),
               observer_cpu_percent_of_own_span=(integration.get('observer_accounting') or {}).get('cpu_percent_of_observed_span'),
               accepted_nice_lifecycle_skips=len(integration.get('nice_lifecycle_skips',[])))
    row['observer_cpu_us_per_completed_request']=row['observer_cpu_ms']*1000/completed if row['observer_cpu_ms'] is not None else None
    for prefix,summary in [('observation_acquisition',observer['observation_duration_us']),
                           ('backend_update_all_ticks',integration['backend_update_us'])]:
        for field in ('mean','p99'):row[f'{prefix}_{field}_us']=summary[field]
    controls=read_rows(run/'weights.csv')
    row['controller_tick_gap_p99_ms']=timing_summary([v/1e6 for v in controller_tick_gaps(controls)])['p99']
    healthy=[dict(control,tick_start_ns=controller_tick_ns(control)) for control in controls
             if control['health']=='healthy' and int(control['backend_ok'])==1]
    row['healthy_control_ticks']=len(healthy)
    for name,start_field,end_field,scale in (
        ('observation_to_tick','observed_mono_ns','tick_start_ns',1e6),
        ('observation_to_backend_begin','observed_mono_ns','update_begin_ns',1e6),
        ('observation_to_backend_end','observed_mono_ns','update_end_ns',1e6),
        ('tick_to_backend_begin','tick_start_ns','update_begin_ns',1000)):
        available = all(c[start_field] is not None and c[end_field] is not None for c in healthy)
        values = [(int(c[end_field])-int(c[start_field]))/scale for c in healthy] if available else []
        timing=timing_summary(values, signed=name=='observation_to_tick')
        for field in ('mean','p99'):row[f'{name}_{field}_{"ms" if scale==1e6 else "us"}']=timing[field]

    completions=read_rows(run/'requests.completions.csv')
    finished={int(r['id']):int(r['finished_ns']) for r in completions}
    arrivals=read_rows(run/'requests.arrivals.csv');offered={}
    intended_by_id={int(r['id']):int(r['intended_ns']) for r in arrivals}
    if (len(completions) != completed or len(arrivals) != completed or len(finished) != completed
            or intended_by_id.keys() != finished.keys()):
        raise ValueError('request lifetimes do not cover the completed workload')
    lifetimes=[(start, finished[i]) for i,start in intended_by_id.items()]
    if (min(intended_by_id.values()) != begin or max(finished.values()) != end
            or any(finish < start for start,finish in lifetimes)):
        raise ValueError('request lifetimes disagree with the measured interval')
    area, multiple_ns = sweep_occupancy_ns(lifetimes, begin, end)
    if area != record['secondary']['full_area_request_ns']:
        raise ValueError('request lifetimes disagree with the recorded unfinished area')
    row.update(two_or_more_unfinished_s=multiple_ns/1e9, two_or_more_unfinished_fraction=multiple_ns/span)
    for arrival in arrivals:
        offered.setdefault(int(arrival['phase']),arrival)
    if list(offered)!=list(range(phase_count)):
        raise ValueError('unexpected offered cohort sequence')
    completion=saved['completion']
    transitions=completion['primary']['transitions']
    expected_windows=[(phase,int(leader['id']),int(leader['intended_ns']),
                       int(leader['intended_ns'])+completion['window_ns'])
                      for phase,leader in offered.items() if phase > 0]
    if (completion['window_ns'] != DEFAULT_WINDOW_NS
            or [(w['phase'],w['arrival_id'],w['start_ns'],w['end_ns']) for w in transitions] != expected_windows):
        raise ValueError('scored windows disagree with the offered transitions')
    window_ends={w['phase']:w['end_ns'] for w in transitions}
    row['transition_window_count']=len(transitions)
    lags=[]
    for stage,letter in enumerate('abc'):
        queue=observer['queues'][stage];total=observer['worker_totals'][stage]
        if total is None or total['completed_stage_count']!=completed:
            raise ValueError('stage completion accounting is incomplete')
        states=observer['sampled_worker_state_dwell_ns'][stage]
        prefix=f'stage_{letter}_'
        row[prefix+'mean_queue_count']=extra['queue_area_request_ns'][stage]/covered
        row[prefix+'peak_queue_count']=queue['max']
        row[prefix+'queue_full_s']=queue['sampled_full_ns']/1e9
        row[prefix+'queue_full_fraction']=queue['sampled_full_ns']/covered
        row[prefix+'queue_occupied_fraction']=queue['sampled_occupied_ns']/covered
        output_ns=states.get('3',states.get(3,0))
        row[prefix+'output_path_s']=output_ns/1e9
        row[prefix+'output_path_fraction']=output_ns/covered
        row[prefix+'output_path_sleep_s']=extra['output_path_sleep_ns'][stage]/1e9
        row[prefix+'output_path_sleep_fraction']=extra['output_path_sleep_ns'][stage]/covered
        row[prefix+'output_full_downstream_sleep_s']=extra['output_full_downstream_sleep_ns'][stage]/1e9
        row[prefix+'output_full_downstream_sleep_fraction']=extra['output_full_downstream_sleep_ns'][stage]/covered
        row[prefix+'cpu_final_ms']=total['cpu_ns_final']/1e6
        row[prefix+'cpu_us_per_completed_request']=total['cpu_ns_final']/1000/completed
        row[prefix+'runnable_delay_final_ms']=total['runnable_delay_ns_final']/1e6
        row[prefix+'runnable_delay_us_per_completed_request']=total['runnable_delay_ns_final']/1000/completed
        row[prefix+'compute_cpu_us_per_completed_request']=total['compute_cpu_ns']/1000/completed
        events=read_rows(run/f'requests.stage-{stage}.csv')
        stage_lags=stage_cohort_lags(identity,stage,events,offered,finished,window_ends)
        if stage and any(a['observed_ns'] > b['observed_ns'] for a,b in zip(lags[-phase_count:],stage_lags)):
            raise ValueError('stage cohort start precedes the previous pipeline stage')
        lags.extend(stage_lags)
        delays=[r['lag_ms'] for r in stage_lags[1:]]
        time_available=[r['window_time_after_stage_start_ns'] for r in stage_lags[1:]]
        row[prefix+'initial_cohort_lag_ms']=stage_lags[0]['lag_ms']
        row[prefix+'transition_cohort_lag_mean_ms']=statistics.mean(delays) if delays else None
        row[prefix+'transition_cohort_lag_max_ms']=max(delays,default=None)
        row[prefix+'windows_without_stage_start']=time_available.count(0)
        row[prefix+'mean_window_time_after_stage_start_ms']=statistics.mean(time_available)/1e6 if time_available else None
    return row,lags,hashes


def aggregate(rows):
    groups=defaultdict(list)
    for row in rows:groups[(row['regime'],row['mode'])].append(row)
    result=[]
    for (regime,mode),runs in sorted(groups.items()):
        for metric in (key for key in runs[0] if key not in IDENTITY):
            present=[run[metric] for run in runs if run[metric] is not None]
            if any(not math.isfinite(value) for value in present):raise ValueError('nonfinite diagnostic')
            complete=len(present)==len(runs)
            result.append({'regime':regime,'mode':mode,'metric':metric,'n_planned_runs':len(runs),
                           'n_available_runs':len(present),'all_available':complete,
                           'total_windows':sum(present) if complete and (metric=='transition_window_count' or
                               metric.endswith('_windows_without_stage_start')) else None,
                           'mean_of_runs':statistics.mean(present) if complete else None,
                           'between_run_sd':statistics.stdev(present) if complete and len(present)>1 else None,
                           'min_run':min(present) if complete else None,'max_run':max(present) if complete else None,
                           'missing_run_ids':','.join(run['id'] for run in runs if run[metric] is None)})
    return result


def write_csv(path,rows):
    with path.open('x',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)


def export(analysis_path,plan_path,output):
    analysis_path,plan_path,output=Path(analysis_path),Path(plan_path),Path(output)
    source=json.loads(analysis_path.read_text());plan=json.loads(plan_path.read_text())
    require_complete(source,plan)
    if digest(plan_path)!=source.get('plan_sha256'):
        raise ValueError('plan hash differs from completed analysis')
    if output.exists():raise FileExistsError(output)
    rows=[];lags=[];inputs={}
    for spec,record in zip(plan['runs'],source['runs']):
        run=(plan_path.parent/'runs'/spec['id']).resolve()
        if Path(record['run_path']).resolve()!=run:raise ValueError('run path differs from exact planned run')
        row,cohorts,hashes=summarize_run(record,run,int(plan['configuration']['capacity']),int(plan['configuration']['phases']))
        rows.append(row);lags.extend(cohorts);inputs[record['id']]=hashes
    groups=aggregate(rows)
    output.mkdir(parents=True,exist_ok=False)
    write_csv(output/'diagnostic-runs.csv',rows)
    write_csv(output/'diagnostic-groups.csv',groups)
    write_csv(output/'stage-cohort-lags.csv',lags)
    manifest={'analysis_path':str(analysis_path.resolve()),'analysis_sha256':digest(analysis_path),
              'plan_path':str(plan_path.resolve()),'plan_sha256':digest(plan_path),
              'exporter_source_sha256':digest(Path(__file__)),
              'diagnostic_helper_sha256':{name:digest(Path(__file__).with_name(name)) for name in
                                           ('analyze_pipeline.py','analyze_integration.py','workload_manifest.py')},
              'source_analysis_code_sha256':source.get('analysis_source_sha256',{}),
              'run_input_sha256':inputs}
    with (output/'input-hashes.json').open('x') as stream:
        json.dump(manifest,stream,indent=2,allow_nan=False);stream.write('\n')
    metadata={'schema':'bpos-explanatory-diagnostics-v2','planned_runs':EXPECTED_RUNS,
              'included_runs':len(rows),'regime_mode_groups':len({(r['regime'],r['mode']) for r in rows}),
              'complete_metric_groups':all(group['all_available'] for group in groups),
              'unavailable_metrics':[group for group in groups if not group['all_available']],
              'accepted_nice_lifecycle_skips':sum(row['accepted_nice_lifecycle_skips'] for row in rows),
              'source_analysis_amendment':source.get('analysis_amendment'),
              'units':'Column suffixes: s=seconds, ms=milliseconds, us=microseconds, fraction=0..1; queue count=requests.',
              'methods':[
                  'All 630 planned runs are included in their fixed order. Each regime/mode summary has 30 whole-run replicates; no request, transition, or scheduler sample is an independent replicate.',
                  'Group means and sample SDs use equally weighted run summaries, not pooled requests. If any run lacks a metric, that group metric remains unavailable; no complete-case replacement is computed.',
                  'Queue/full/output-path dwell uses zero-order hold between observer frames, clipped to first intended arrival through last completion. These are sampled approximations, not exact state-transition traces.',
                  'Output-path sleep additionally requires worker_state 3 and OS S/D. The stricter downstream-full variant also requires a held job and a full next-stage queue. Neither establishes an exact kernel blocking reason.',
                  'Saved dwell includes all frames; unhealthy dwell and coverage are reported. No frames or runs are removed for yielding inconvenient outcomes.',
                  'Final cumulative stage CPU/runnable-delay totals are divided by the number of completed requests in that run. Kernel counters are lagged; final accounting excludes some worker log/sync cleanup.',
                  'Initial cohort lag is separate. Each run supplies a mean and maximum over later stage-local cohort lags; those transitions are not additional replicates.',
                  'Sampled OS runnable dwell uses the observer-covered interval. Exact time with two unfinished requests uses the full offered-to-drained interval and bounds how often two stages can advance distinct requests.',
                  'Scored windows start at the offered change. A stage first starting the new cohort at or beyond the window end contributes zero available time. Initial cohorts have no window. The time after a stage starts bounds the opportunity to learn a new cost.',
                  'Controller observation-to-tick/begin/end timings use healthy backend-ok ticks. Begin/end bound backend update/readback, not kernel consumption. All-tick backend latency and total controller/observer CPU retain their original lifetime scope.',
                  'BPF backend duration includes update plus readback; nice applies discrete thread controls within the interval. Linux uses a dry shadow backend, so its update intervals are not actual publications. Held-out diagnostics-off traces cannot supply actual kernel-consumption lag.',
                  'These are secondary explanatory measurements, not additional treatment-effect tests or a claim that weights reserve CPU service. No bootstrap, paired effect, selected winning trace, or outcome-driven exclusion is added.',
              ],'python':sys.version,
              'artifact_sha256':{p.name:digest(p) for p in output.iterdir() if p.is_file()}}
    with (output/'diagnostics.json').open('x') as stream:
        json.dump(metadata,stream,indent=2,allow_nan=False);stream.write('\n')
    return metadata


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--analysis',type=Path,required=True)
    parser.add_argument('--plan',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args();result=export(args.analysis,args.plan,args.output)
    print(json.dumps({'output':str(args.output),'included_runs':result['included_runs'],
                      'complete_metric_groups':result['complete_metric_groups']}))
    return 0 if result['complete_metric_groups'] else 1


if __name__=='__main__':raise SystemExit(main())
