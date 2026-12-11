#!/usr/bin/env python3
"""Analyze saved overhead trials without launching workloads or replacing evidence.

Task CPU samples are lower bounds through each task's last sample. BPF runtime
is measured with profiling enabled and excludes kernel work outside BPF. Paired
diagnostics effects use whole runs, retain failures, and are descriptive at n=3.
"""
import argparse
from collections import defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re

from analyze_campaign import paired_bootstrap
from analyze_integration import analyze_run, integer, publication_bounds, read_rows, summary, weights


METRICS = {
    'transition_area_request_ms':'Higher means more unfinished-request area.',
    'drain_elapsed_ms':'Higher means longer from first intended arrival to final completion.',
    'mean_latency_ms':'Higher means longer mean intended-arrival-to-completion latency.',
    'throughput_per_s':'Higher means more completed requests per drain interval.',
}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def exact_observer_accounting(log):
    matches=re.findall(r'observer_cpu_ns=(\d+)\s+observer_wall_ns=(\d+)\s+observer_samples=(\d+)',log)
    if not matches:
        return None
    if len(matches)!=1:
        raise ValueError('duplicate final observer CPU accounting records')
    cpu,wall,samples=map(int,matches[0])
    if not 0<cpu<=wall or samples<=0:
        raise ValueError('invalid final observer CPU accounting')
    return {'measurement':'terminal_thread_cpu_counter','cpu_ns':cpu,'wall_ns':wall,'samples':samples,
            'cpu_percent_of_observer_wall':100*cpu/wall,'cpu_us_per_observation':cpu/samples/1000,
            'interpretation':'Exact observer thread CPU interval through observation-log sync_data, including sampling, publication, serialization, and wakeups. Initial affinity setup and the final accounting print are excluded. Acquisition-duration samples cover only part of this work.'}


def task_cpu_summary(rows, observations, controls, end_ns):
    """Attribute a unique remaining benchmark helper to the current observer design."""
    issues=[]
    sources={integer(row,'source_pid') for row in controls if integer(row,'source_pid')>0}
    source_pid=next(iter(sources)) if len(sources)==1 else None
    if source_pid is None:
        issues.append({'code':'ambiguous_benchmark_pid','pids':sorted(sources)})
    workers={integer(row,'tid') for row in observations if integer(row,'tid')>0}
    worker_starts={integer(row,'tid'):integer(row,'start_ticks') for row in observations
                   if integer(row,'tid')>0 and 'start_ticks' in row}
    grouped=defaultdict(list)
    identities=defaultdict(set)
    for row in rows:
        pid,tid,start=(integer(row,key) for key in ('pid','tid','start_ticks'))
        if min(pid,tid,start)<=0:
            issues.append({'code':'invalid_task_identity','pid':pid,'tid':tid})
            continue
        grouped[(pid,tid,start)].append(row)
        identities[(pid,tid)].add(start)
    for (pid,tid),starts in identities.items():
        if len(starts)!=1:
            issues.append({'code':'task_identity_reused','pid':pid,'tid':tid})
    tasks=[]
    for (pid,tid,start),samples in sorted(grouped.items()):
        samples=sorted(samples,key=lambda row:integer(row,'time_ns'))
        for before,after in zip(samples,samples[1:]):
            if integer(before,'time_ns')>=integer(after,'time_ns'):
                issues.append({'code':'duplicate_task_timestamp','pid':pid,'tid':tid})
            if any(integer(after,key)<integer(before,key) for key in ('cpu_ns','runnable_delay_ns')):
                issues.append({'code':'task_counter_regressed','pid':pid,'tid':tid})
        first,last=samples[0],samples[-1]
        if integer(last,'time_ns')>end_ns:
            issues.append({'code':'task_sample_after_observation_end','pid':pid,'tid':tid})
        role='other_process_task'
        if pid==source_pid:
            role='benchmark_main' if tid==pid else 'worker' if tid in workers else 'unclassified_benchmark_helper'
            if role=='worker' and worker_starts.get(tid)!=start:
                issues.append({'code':'task_worker_identity_mismatch','tid':tid})
        tasks.append({'pid':pid,'tid':tid,'start_ticks':start,'role':role,'samples':len(samples),
                      'first_sample_ns':integer(first,'time_ns'),'last_sample_ns':integer(last,'time_ns'),
                      'cpu_ns_first':integer(first,'cpu_ns'),'cpu_ns_last':integer(last,'cpu_ns'),
                      'cpu_ns_sampled_delta_lower_bound':integer(last,'cpu_ns')-integer(first,'cpu_ns'),
                      'cpu_ns_lifetime_lower_bound':integer(last,'cpu_ns'),
                      'runnable_delay_ns_sampled_delta':integer(last,'runnable_delay_ns')-integer(first,'runnable_delay_ns'),
                      'last_sample_to_observation_end_ms':(end_ns-integer(last,'time_ns'))/1e6})
    helpers=[task for task in tasks if task['role']=='unclassified_benchmark_helper']
    observer=None
    if len(helpers)==1 and helpers[0]['samples']>=2:
        helpers[0]['role']='inferred_observer'
        observer=helpers[0]
    else:
        issues.append({'code':'observer_identity_not_unique','candidates':[t['tid'] for t in helpers]})
    observed_workers={task['tid'] for task in tasks if task['role']=='worker'}
    if len(workers)!=3 or observed_workers!=workers:
        issues.append({'code':'sampled_worker_coverage_missing','expected':sorted(workers),'sampled':sorted(observed_workers)})
    processes=[]
    for pid in sorted({task['pid'] for task in tasks}):
        selected=[task for task in tasks if task['pid']==pid]
        processes.append({'pid':pid,'role':'benchmark' if pid==source_pid else 'other_sampled_child',
                          'sampled_threads':len(selected),
                          'sum_task_cpu_ns_lifetime_lower_bound':sum(t['cpu_ns_lifetime_lower_bound'] for t in selected),
                          'sum_task_cpu_ns_sampled_delta_lower_bound':sum(t['cpu_ns_sampled_delta_lower_bound'] for t in selected)})
    return {'recorded':bool(rows),'issues':issues,'benchmark_pid':source_pid,'worker_tids':sorted(workers),
            'observer':observer,'tasks':tasks,'processes':processes,
            'interpretation':'Per-task cumulative CPU through the last successful sample is a lifetime lower bound; last-minus-first excludes work before the first sample. Neither includes the unobserved exit tail. Last-sample gap is time to the runner observation endpoint, not a CPU-error bound. Observer identity is inferred from the current one-helper benchmark design.'}


def bpf_profile_summary(before, after):
    """Match loaded program identity, allowing bpftool's omitted zero counters."""
    issues=[]
    start={int(program['id']):program for program in before}
    finish={int(program['id']):program for program in after}
    if len(start)!=len(before) or len(finish)!=len(after):
        issues.append({'code':'duplicate_bpf_program_id'})
    if set(start)!=set(finish):
        issues.append({'code':'bpf_program_set_changed','missing':sorted(set(start)-set(finish)),
                       'unexpected':sorted(set(finish)-set(start))})
    programs=[]
    for identifier in sorted(set(start)&set(finish)):
        first,last=start[identifier],finish[identifier]
        if any(first.get(key)!=last.get(key) for key in ('name','tag','type')):
            issues.append({'code':'bpf_program_identity_changed','id':identifier})
        for sample in (first,last):
            if ('run_time_ns' in sample)!=('run_cnt' in sample):
                issues.append({'code':'partial_bpf_runtime_counters','id':identifier})
        # tools/bpf/bpftool/prog.c emits both fields only if run_time_ns != 0.
        runtime=int(last.get('run_time_ns',0))-int(first.get('run_time_ns',0))
        count=int(last.get('run_cnt',0))-int(first.get('run_cnt',0))
        if runtime<0 or count<0 or runtime>0 and count==0:
            issues.append({'code':'bpf_runtime_counter_regressed_or_inconsistent','id':identifier})
        programs.append({'id':identifier,'name':last.get('name'),'type':last.get('type'),'tag':last.get('tag'),
                         'run_time_ns_delta':runtime,'run_cnt_delta':count,
                         'mean_runtime_ns_per_call':runtime/count if count>0 else None})
    runtime=sum(program['run_time_ns_delta'] for program in programs)
    count=sum(program['run_cnt_delta'] for program in programs)
    if not programs or runtime<=0 or count<=0:
        issues.append({'code':'positive_bpf_profile_missing'})
    return {'recorded':True,'profiling_enabled':True,'issues':issues,'programs':programs,
            'sum_run_time_ns_delta':runtime,'sum_run_cnt_delta':count,
            'aggregate_mean_runtime_ns_per_call':runtime/count if count>0 else None,
            'interpretation':'BPF_ENABLE_STATS profiling was enabled during this measurement and itself changes overhead. These are matching-program start/end counter deltas, before loader detach. Kernel scheduler work outside BPF and post-snapshot teardown are excluded; this is not total scheduler overhead.'}


def publication_latency(controls, events):
    """Use the first actually captured running read per epoch; do not invent reads."""
    issues=[]
    publications={integer(row,'epoch'):row for row in controls if row['backend']=='bpos' and integer(row,'backend_ok')==1}
    first={}
    earliest_begin={}
    for event in events:
        if integer(event,'present')!=1:
            continue
        epoch=integer(event,'epoch')
        publication=publications.get(epoch)
        if publication is None:
            issues.append({'code':'consumption_without_publication','epoch':epoch})
            continue
        if weights(event,'w_')!=weights(publication) or integer(event,'updated_mono_ns')!=integer(publication,'update_begin_ns'):
            issues.append({'code':'consumption_tuple_mismatch','epoch':epoch})
            continue
        start, end = integer(event,'read_begin_ns'), integer(event,'read_ns')
        if start > end:
            issues.append({'code':'kernel_read_time_order','epoch':epoch})
            continue
        earliest_begin[epoch] = min(earliest_begin.get(epoch,start), start)
        if epoch not in first or end < integer(first[epoch],'read_ns'):
            first[epoch]=event
    rows=[]
    for epoch,event in sorted(first.items()):
        publication=publications[epoch]
        begin,end=integer(publication,'update_begin_ns'),integer(publication,'update_end_ns')
        write_begin,write_end,source=publication_bounds(publication)
        read_end=integer(event,'read_ns')
        read_begin=earliest_begin[epoch]
        observed=integer(publication,'observed_mono_ns')
        if read_end < write_begin:
            issues.append({'code':'consumption_precedes_publication','epoch':epoch})
            continue
        rows.append({'epoch':epoch,'health':publication['health'],'first_read_ns':read_end,
                     'earliest_read_begin_ns':read_begin,
                     'first_tid':integer(event,'tid'),'first_stage':integer(event,'stage'),
                     'update_begin_ns':begin,'update_end_ns':end,'observed_mono_ns':observed,
                     'write_bound_source':source,'write_begin_bound_ns':write_begin,'write_end_bound_ns':write_end,
                     'visibility_to_first_read_lower_us':max(0,read_begin-write_end)/1000,
                     'visibility_to_first_read_upper_us':(read_end-write_begin)/1000,
                     'first_consume_since_update_end_signed_us':(read_end-end)/1000,
                     'first_consume_since_update_begin_us':(read_end-begin)/1000,
                     'observation_to_first_read_end_ms':(read_end-observed)/1e6 if 0<observed<=read_end else None})
    consumed={row['epoch'] for row in rows}
    return {'recorded':bool(events),'issues':issues,'successful_publications':len(publications),
            'consumed_publications':len(consumed),'unobserved_publication_epochs':sorted(set(publications)-consumed),
            'first_read_before_backend_return':sum(row['first_read_ns']<row['update_end_ns'] for row in rows),
            **{field:summary(row[field] for row in rows) for field in (
                'visibility_to_first_read_lower_us','visibility_to_first_read_upper_us',
                'first_consume_since_update_end_signed_us','first_consume_since_update_begin_us',
                'observation_to_first_read_end_ms')},
            **{'observation_to_backend_'+edge+'_ms':summary(
                (integer(p,'update_'+edge+'_ns')-integer(p,'observed_mono_ns'))/1e6
                for p in publications.values() if 0<integer(p,'observed_mono_ns')<=integer(p,'update_'+edge+'_ns'))
               for edge in ('begin','end')},
            'epochs':rows,
            'interpretation':'Bounds enclose visibility to the earliest captured read per epoch. First TID and stage identify the earliest read end. Older traces use the wider backend interval including readback. Summaries describe the lower and upper endpoints separately.'}


def run_record(directory, spec):
    path=directory/spec['id']
    record={'id':spec['id'],'block':spec['block'],'mode':spec['mode'],
            'diagnostics':bool(spec['diagnostics']),'profile_bpf':bool(spec['profile_bpf']),
            'task_cpu_requested':bool(spec['task_cpu']),'usable':False,'issues':[],
            'manifest_sha256':spec['manifest_sha256'],'input_sha256':{},'metrics':None,
            'task_cpu':None,'observer_cpu':None,'bpf_profile':None,'publication_latency':None,'integration':None}
    try:
        receipt=json.loads((path/'verification.json').read_text())
        integrated=analyze_run(path)
        record['input_sha256'].update(integrated['input_sha256'])
        config=receipt['configuration'];record['configuration']=config
        if not receipt.get('passed') or not integrated['passed']:
            record['issues'].append({'code':'run_or_integration_failed','details':integrated['issues']})
        if record['diagnostics'] and not integrated['full_integration_verified']:
            record['issues'].append({'code':'required_kernel_integration_missing'})
        for key in ('runtime_worker_policy_recorded','runtime_worker_identity_recorded','terminal_acknowledgment_required_and_completed'):
            if not integrated[key]:record['issues'].append({'code':'runtime_evidence_missing','field':key})
        if receipt['mode']!=spec['mode'] or any(bool(config.get(key))!=bool(spec[key]) for key in ('diagnostics','profile_bpf','task_cpu')):
            record['issues'].append({'code':'run_configuration_differs_from_overhead_plan'})
        if receipt['manifest_sha256']!=spec['manifest_sha256'] or digest(path/'manifest.csv')!=spec['manifest_sha256']:
            record['issues'].append({'code':'manifest_differs_from_overhead_plan'})
        binary=path/'binary-sha256.json'
        if binary.exists():
            record['input_sha256'][binary.name]=digest(binary)
            record['binary_sha256']=json.loads(binary.read_text())
        else:record['issues'].append({'code':'binary_hashes_missing'})
        completion=integrated['completion']
        if completion['status']=='complete' and completion['primary'] is not None:
            secondary=completion['secondary']
            record['metrics']={'transition_area_request_ms':completion['primary']['mean_transition_area_request_ms'],
                               'drain_elapsed_ms':secondary['drained_elapsed_ns']/1e6,
                               'mean_latency_ms':secondary['mean_latency_ms'],
                               'throughput_per_s':secondary['completed_throughput_per_s']}
        else:record['issues'].append({'code':'complete_transition_metric_missing'})
        record['integration']={key:integrated[key] for key in ('passed','full_integration_verified','limitations',
                              'controller_accounting','backend_update_us','controller_tick_gap_ms','map_update_us')}
        record['integration']['observation_duration_us']=integrated['observer']['observation_duration_us']
        controls=read_rows(path/'weights.csv');observations=read_rows(path/'requests.observations.csv')
        exact=exact_observer_accounting((path/'benchmark.log').read_text())
        candidates=[path/name for name in ('task-cpu.csv','tasks.csv') if (path/name).exists()]
        if spec['task_cpu'] or candidates:
            if len(candidates)!=1:
                record['issues'].append({'code':'task_cpu_file_missing_or_ambiguous'})
            else:
                task_path=candidates[0];record['input_sha256'][task_path.name]=digest(task_path)
                record['task_cpu']=task_cpu_summary(read_rows(task_path),observations,controls,receipt['observation_end_ns'])
                record['issues'].extend(record['task_cpu']['issues'])
        record['observer_cpu']=exact
        if exact is None:
            sampled=(record.get('task_cpu') or {}).get('observer')
            if sampled is not None:
                record['observer_cpu']={'measurement':'sampled_lifetime_cpu_lower_bound',
                                        'cpu_ns':sampled['cpu_ns_lifetime_lower_bound'],
                                        'last_sample_to_observation_end_ms':sampled['last_sample_to_observation_end_ms']}
            else:record['issues'].append({'code':'observer_cpu_measurement_missing'})
        if spec['profile_bpf']:
            for name in ('bpf-stats-start.json','bpf-stats-end.json'):
                record['input_sha256'][name]=digest(path/name)
            record['bpf_profile']=bpf_profile_summary(json.loads((path/'bpf-stats-start.json').read_text()),json.loads((path/'bpf-stats-end.json').read_text()))
            record['issues'].extend(record['bpf_profile']['issues'])
        if spec['diagnostics'] and spec['mode'] not in ('linux','nice'):
            record['publication_latency']=publication_latency(controls,read_rows(path/'kernel.csv'))
            record['issues'].extend(record['publication_latency']['issues'])
        record['usable']=not record['issues']
    except (OSError,ValueError,KeyError,TypeError,csv.Error) as error:
        record['issues'].append({'code':'run_input_error','detail':str(error)})
    return record


def paired_diagnostics(specs, records, seed=20261130, resamples=20000):
    candidates=[spec for spec in specs if spec['mode']=='full' and not spec['profile_bpf']]
    grouped=defaultdict(lambda:defaultdict(list))
    for spec in candidates:
        grouped[str(spec['block'])][bool(spec['diagnostics'])].append(spec)
    failures=[];pairs=[]
    for block,conditions in sorted(grouped.items()):
        if len(conditions[False])!=1 or len(conditions[True])!=1:
            failures.append({'block':block,'code':'missing_or_duplicate_diagnostics_condition'})
            continue
        off,on=(records.get(conditions[flag][0]['id']) for flag in (False,True))
        if not off or not on or not off['usable'] or not on['usable']:
            failures.append({'block':block,'code':'failed_or_missing_planned_run'})
            continue
        if off['manifest_sha256']!=on['manifest_sha256'] or off.get('binary_sha256')!=on.get('binary_sha256'):
            failures.append({'block':block,'code':'paired_work_or_binary_mismatch'})
            continue
        if off['task_cpu_requested']!=on['task_cpu_requested']:
            failures.append({'block':block,'code':'unmatched_task_cpu_sampling'})
            continue
        matched=('capacity','worker_cpu','control_cpu','static','frozen','profile_bpf')
        if any(off['configuration'].get(key)!=on['configuration'].get(key) for key in matched):
            failures.append({'block':block,'code':'paired_runtime_configuration_mismatch'})
            continue
        pairs.append({'block':block,'off_run':off['id'],'on_run':on['id'],'metrics':{
            metric:{'off':off['metrics'][metric],'on':on['metrics'][metric],
                    'difference':on['metrics'][metric]-off['metrics'][metric],
                    'percent_difference':100*(on['metrics'][metric]-off['metrics'][metric])/off['metrics'][metric] if off['metrics'][metric]!=0 else None}
            for metric in METRICS}})
    effects={}
    if not failures and pairs:
        for index,metric in enumerate(METRICS):
            values=[pair['metrics'][metric] for pair in pairs]
            percentages=[value['percent_difference'] for value in values]
            effects[metric]={'absolute':paired_bootstrap([value['difference'] for value in values],seed+index,resamples),
                             'percent':paired_bootstrap(percentages,seed+index,resamples) if all(value is not None for value in percentages) else None,
                             'interpretation':METRICS[metric]}
    return {'status':'complete' if pairs and not failures else 'blocked','planned_pairs':len(grouped),
            'failures':failures,'pairs':pairs if not failures else None,'effects':effects or None,
            'direction':'Diagnostics on minus diagnostics off; percent is 100*(on-off)/off for each paired block.',
            'uncertainty':'Whole-run paired percentile bootstrap, 20,000 resamples by default. Three pairs provide descriptive uncertainty only; no small-overhead or performance-benefit claim is established by this sample size.'}


def analyze_overhead(directory, integration_summary=None, seed=20261130, resamples=20000):
    directory=Path(directory);plan_path=directory/'overheadplan.json'
    plan=json.loads(plan_path.read_text());specs=plan['runs']
    ids=[spec['id'] for spec in specs]
    if not specs or len(set(ids))!=len(ids) or any(Path(name).name!=name or name in ('.','..') for name in ids):
        raise ValueError('overhead plan must contain unique single-component run IDs')
    records={spec['id']:run_record(directory,spec) for spec in specs}
    issues=[]
    comparison=paired_diagnostics(specs,records,seed,resamples)
    expected_pairs=int(plan.get('diagnostic_pairs',3))
    if comparison['planned_pairs']!=expected_pairs:
        issues.append({'code':'diagnostics_pair_count_mismatch','expected':expected_pairs,'actual':comparison['planned_pairs']})
        comparison.update(status='blocked',effects=None,pairs=None)
    if comparison['status']!='complete':issues.append({'code':'diagnostics_comparison_incomplete'})
    failures=[{'id':r['id'],'issues':r['issues']} for r in records.values() if not r['usable']]
    context=None
    if integration_summary is not None:
        path=Path(integration_summary);prior=json.loads(path.read_text())
        context={'path':str(path),'sha256':digest(path),'passed':prior.get('passed'),
                 'scope':'Earlier integration timing context, excluded from overhead paired replicates.',
                 'normal_runs':[{key:run[key] for key in ('id','controller_accounting','backend_update_us','controller_tick_gap_ms')} |
                                {'observation_duration_us':run['observer']['observation_duration_us']} for run in prior.get('normal_runs',[])]}
    return {'schema':'bpos-overhead-analysis-v1','passed':not issues and not failures,'plan_sha256':digest(plan_path),
            'plan':plan,'issues':issues,'failures':failures,'runs':list(records.values()),
            'diagnostics_comparison':comparison,'integration_context':context,
            'analysis_source_sha256':{name:digest(Path(__file__).with_name(name)) for name in ('analyze_overhead.py','analyze_campaign.py','analyze_integration.py','analyze_pipeline.py')},
            'bootstrap':{'seed':seed,'resamples':resamples},
            'limitations':['Task CPU sampling and BPF profiling themselves affect execution; comparisons keep declared instrumentation matched.',
                           'Observer acquisition duration covers acquiring state and OS counters; it excludes some CSV, synchronization, and timer work and is not full observer CPU cost.',
                           'The terminal observer thread CPU record is preferred. Optional inferred task samples are lower bounds, with explicit first/last coverage and no final exit sample.',
                           'BPF callback profiling is not total scheduler overhead and excludes kernel work outside the measured BPF invocation.',
                           'Unconsumed publication epochs are reported without invented kernel response times.',
                           'All planned failures remain listed; missing pairs suppress effects rather than producing complete-case comparisons.']}


def write_rows(path, rows):
    with path.open('x',newline='') as stream:
        if rows:
            writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
            writer.writeheader();writer.writerows(rows)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runs',type=Path,required=True)
    parser.add_argument('--integration-summary',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--seed',type=int,default=20261130)
    parser.add_argument('--resamples',type=int,default=20000)
    args=parser.parse_args()
    result=analyze_overhead(args.runs,args.integration_summary,args.seed,args.resamples)
    args.output.mkdir(parents=True,exist_ok=False)
    tasks=[];programs=[];publications=[];runs=[]
    for run in result['runs']:
        for task in (run.get('task_cpu') or {}).get('tasks',[]):tasks.append({'run_id':run['id'],**task})
        for program in (run.get('bpf_profile') or {}).get('programs',[]):programs.append({'run_id':run['id'],**program})
        for publication in (run.get('publication_latency') or {}).get('epochs',[]):publications.append({'run_id':run['id'],**publication})
        integration=run.get('integration') or {};observer=(run.get('task_cpu') or {}).get('observer') or {}
        runs.append({key:run[key] for key in ('id','block','mode','diagnostics','profile_bpf','usable')} |
                    {metric:(run.get('metrics') or {}).get(metric) for metric in METRICS} |
                    {'controller_cpu_ms':(integration.get('controller_accounting') or {}).get('cpu_ms'),
                     'observer_cpu_ns':(run.get('observer_cpu') or {}).get('cpu_ns'),
                     'observer_cpu_measurement':(run.get('observer_cpu') or {}).get('measurement'),
                     'backend_update_p99_us':integration.get('backend_update_us',{}).get('p99'),
                     'observation_acquisition_p99_us':integration.get('observation_duration_us',{}).get('p99'),
                     'observer_cpu_ns_lifetime_lower_bound':observer.get('cpu_ns_lifetime_lower_bound'),
                     'observer_last_sample_gap_ms':observer.get('last_sample_to_observation_end_ms'),
                     'profiled_bpf_runtime_ns':(run.get('bpf_profile') or {}).get('sum_run_time_ns_delta')})
    write_rows(args.output/'runs.csv',runs)
    write_rows(args.output/'task-cpu.csv',tasks)
    write_rows(args.output/'bpf-program-runtime.csv',programs)
    write_rows(args.output/'publication-latency.csv',publications)
    effects=[]
    for metric,effect in (result['diagnostics_comparison']['effects'] or {}).items():
        percent=effect['percent'] or {};ci=percent.get('ci95') or [None,None]
        effects.append({'metric':metric,'n_pairs':percent.get('n_pairs'),'mean_paired_percent':percent.get('mean_difference'),
                        'ci95_low_percent':ci[0],'ci95_high_percent':ci[1]})
    write_rows(args.output/'diagnostics-effects.csv',effects)
    result['artifact_sha256']={path.name:digest(path) for path in args.output.iterdir() if path.is_file()}
    with (args.output/'analysis.json').open('x') as stream:
        json.dump(result,stream,indent=2,allow_nan=False);stream.write('\n')
    print(json.dumps({'output':str(args.output),'passed':result['passed'],'runs':len(result['runs']),
                      'failed_runs':len(result['failures']),'paired_status':result['diagnostics_comparison']['status']}))
    return 0 if result['passed'] else 1


if __name__=='__main__':
    raise SystemExit(main())
