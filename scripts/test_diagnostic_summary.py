"""Diagnostics safety/measurement tests: synthetic files only, no workloads."""
import copy
import json
import math
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from analyze_integration import analyze_run
from summarize_diagnostics import (IDENTITY, MODES, REGIMES, aggregate, digest,
                                   export, extra_dwell, require_complete, stage_cohort_lags, summarize_run)
from test_integration_analysis import fixture, read_rows, write_csv


def design(directory):
    """Only the fixed-matrix envelope, with no performance outcomes."""
    plan = {'role':'evaluation', 'configuration':{
        'blocks':30, 'rates':dict(zip(REGIMES,(40,105,160))), 'capacity':8, 'phases':6},
        'runs':[]}
    for block in range(1,31):
        for regime in REGIMES:
            for mode in MODES:
                plan['runs'].append(dict(id=f'b{block:02}-{regime}-{mode}',
                                         block=block,regime=regime,mode=mode))
    source = {'schema':'bpos-campaign-analysis-v1', 'role':'evaluation',
              'complete':True, 'issues':[], 'failures':[],
              'planned_runs':630, 'usable_runs':630,
              'configuration':copy.deepcopy(plan['configuration']),
              'analysis_source_sha256':{}, 'runs':[]}
    for spec in plan['runs']:
        source['runs'].append({**spec,'usable':True,'issues':[], 'integration':{'passed':True},
                               'run_path':str(Path(directory)/'runs'/spec['id'])})
    return source,plan


def trace_record(directory, mode='full', edit_controls=None):
    run=fixture(directory,mode)
    if edit_controls:
        controls=read_rows(run/'weights.csv')
        edit_controls(controls)
        write_csv(run/'weights.csv',controls)
    result=analyze_run(run)
    if not result['passed']:
        raise AssertionError(result['issues'])
    # Match the actual persisted JSON interface, including integer object keys.
    text=json.dumps(result)
    (run/'integration.json').write_text(text)
    saved=json.loads(text)
    return run,{'id':'b01-quiet-'+mode,'block':1,'regime':'quiet','mode':mode,
                'integration':saved,'secondary':saved['completion']['secondary'],
                'input_sha256':copy.deepcopy(saved['input_sha256'])}


class DiagnosticTests(unittest.TestCase):
    def test_tick_timing_uses_recorded_start_and_preserves_legacy_unknown(self):
        for explicit in (True,False):
            def update(rows):
                for r in rows:
                    observed=int(r['observed_mono_ns'])
                    extra_ms = (int(r['update_begin_ns']) - int(r['time_ns'])) / 1e6
                    r['time_ns']=r['update_begin_ns']
                    r['observation_age_ms']=str((int(r['time_ns'])-observed)/1e6)
                    for stage in 'abc':
                        if r['sample_age_'+stage+'_ms'] != 'NaN':
                            r['sample_age_'+stage+'_ms'] = str(float(r['sample_age_'+stage+'_ms']) + extra_ms)
                    if explicit:
                        r.update(tick_start_ns=str(observed-500),map_publish_begin_ns='',map_publish_end_ns='')
                    else:
                        for field in ('tick_start_ns','estimator_ns','map_publish_begin_ns','map_publish_end_ns'):
                            del r[field]
            with self.subTest(explicit=explicit), tempfile.TemporaryDirectory() as directory:
                run,record=trace_record(directory,'linux',update)
                row,_,_=summarize_run(record,run,8,2)
                self.assertEqual(row['tick_to_backend_begin_mean_us'],1001.5 if explicit else None)
                self.assertEqual(row['observation_to_tick_mean_ms'],-.0005 if explicit else None)
                self.assertEqual(row['controller_tick_gap_p99_ms'] is None,not explicit)
                self.assertAlmostEqual(row['observation_to_backend_begin_mean_ms'],1.001)

    def test_exact_complete_matrix_required(self):
        source,plan=design('/not/read')
        require_complete(source,plan)
        for change in ('incomplete','failed','missing_block','reordered','duplicate','unusable'):
            with self.subTest(change=change):
                s,p=copy.deepcopy(source),copy.deepcopy(plan)
                if change=='incomplete':s['complete']=False
                elif change=='failed':s['failures']=[{'id':'failed'}]
                elif change=='missing_block':
                    p['runs']=p['runs'][21:];s['runs']=s['runs'][21:]
                    s['planned_runs']=s['usable_runs']=609
                elif change=='reordered':s['runs'][0],s['runs'][1]=s['runs'][1],s['runs'][0]
                elif change=='duplicate':p['runs'][1]=p['runs'][0]
                elif change=='unusable':s['runs'][0]['usable']=False
                with self.assertRaises(ValueError):require_complete(s,p)

    def test_incomplete_export_refused_before_raw_reads_or_output_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source,plan=design(root)
            source['complete']=False
            (root/'analysis.json').write_text(json.dumps(source))
            (root/'plan.json').write_text(json.dumps(plan))
            with patch('summarize_diagnostics.summarize_run') as read_run:
                with self.assertRaisesRegex(ValueError,'complete, issue-free'):
                    export(root/'analysis.json',root/'plan.json',root/'out')
                read_run.assert_not_called()
            self.assertFalse((root/'out').exists())

    def test_all_modes_saved_trace_units_and_lifecycle_scope(self):
        for mode in MODES:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                run,record=trace_record(directory,mode)
                row,lags,hashes=summarize_run(record,run,8,2)
                self.assertEqual(row['completed_requests'],2)
                self.assertEqual(row['work_interval_s'],1.1)
                self.assertEqual(row['healthy_control_ticks'],2)
                self.assertEqual(row['observation_to_tick_mean_ms'],1)
                self.assertAlmostEqual(row['observation_to_backend_end_mean_ms'],1.003)
                self.assertEqual(row['tick_to_backend_begin_mean_us'],1)
                self.assertEqual(row['sampled_two_or_more_runnable_fraction'],1)
                self.assertEqual(row['two_or_more_unfinished_fraction'],0)
                self.assertEqual(row['two_or_more_unfinished_s'],0)
                self.assertEqual(row['stage_a_cpu_us_per_completed_request'],20000)
                self.assertEqual(row['stage_a_runnable_delay_us_per_completed_request'],1500)
                self.assertEqual(row['stage_a_transition_cohort_lag_mean_ms'],100)
                self.assertEqual(row['transition_window_count'],1)
                self.assertEqual(row['stage_a_windows_without_stage_start'],0)
                self.assertEqual(row['stage_a_mean_window_time_after_stage_start_ms'],1400)
                self.assertEqual(row['stage_a_output_path_sleep_s'],0)
                self.assertIsNone(row['observer_cpu_ms'])
                self.assertEqual(len(lags),6)
                self.assertEqual({lag['lag_ms'] for lag in lags},{100})
                self.assertEqual(hashes['integration.json'],digest(run/'integration.json'))

    def test_cohort_start_at_the_end_has_no_exposure_and_initial_is_unscored(self):
        offered={i:{'id':i,'intended_ns':100*i} for i in range(5)}
        starts=(0, 100, 249, 350, 455)
        events=[dict(phase=i, id=i, stage=0, observed_ns=s) for i,s in enumerate(starts)]
        ends={i:100*i+50 for i in range(1,5)}
        lags=stage_cohort_lags({}, 0, events, offered, {i:s+1 for i,s in enumerate(starts)}, ends)
        self.assertEqual([r['stage_started_in_window'] for r in lags], [None,True,True,False,False])
        self.assertEqual([r['window_time_after_stage_start_ns'] for r in lags], [None,50,1,0,0])

    def test_sampled_dwell_is_clipped_and_output_path_is_not_exact_blocking(self):
        observations=[]
        for timestamp in (0,20,40):
            for stage in range(3):
                observations.append(dict(run_id=7,time_ns=timestamp,stage=stage,
                    healthy=int(timestamp!=20),held=int(stage==0),
                    queued=(1 if timestamp==0 else 2) if stage==0 else 8 if stage==1 else 0,
                    worker_state=3 if stage==0 else 1,
                    os_state=ord('S') if timestamp==0 else ord('R')))
        result=extra_dwell(observations,10,35,8)
        self.assertEqual(result['covered_ns'],25)
        self.assertEqual(result['unhealthy_ns'],15)
        self.assertEqual(result['queue_area_request_ns'],[40,200,0])
        self.assertEqual(result['output_path_sleep_ns'],[10,0,0])
        self.assertEqual(result['output_full_downstream_sleep_ns'],[10,0,0])
        # Output-path sleep without a full downstream queue is a distinct proxy.
        observations[1]['queued']=7
        result=extra_dwell(observations,10,35,8)
        self.assertEqual(result['output_path_sleep_ns'][0],10)
        self.assertEqual(result['output_full_downstream_sleep_ns'][0],0)

    def test_missing_observation_stage_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            run,_=trace_record(directory)
            rows=read_rows(run/'requests.observations.csv');rows.pop()
            with self.assertRaisesRegex(ValueError,'complete observation frames'):
                extra_dwell(rows,1000000000,2500000000,8)

    def test_changed_raw_input_and_saved_accounting_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            run,record=trace_record(directory)
            with (run/'weights.csv').open('a') as stream:stream.write('\n')
            with self.assertRaisesRegex(ValueError,'changed input weights.csv'):
                summarize_run(record,run,8,2)
        with tempfile.TemporaryDirectory() as directory:
            run,record=trace_record(directory)
            saved=json.loads((run/'integration.json').read_text())
            saved['controller_accounting']['cpu_ms']+=1
            (run/'integration.json').write_text(json.dumps(saved))
            with self.assertRaisesRegex(ValueError,'saved controller_accounting differs'):
                summarize_run(record,run,8,2)

    def test_stage_cohort_must_be_first_offered_request(self):
        with tempfile.TemporaryDirectory() as directory:
            run,record=trace_record(directory)
            path=run/'requests.stage-0.csv';rows=read_rows(path)
            rows[0]['id']=1;write_csv(path,rows)
            # Even a mutually consistent hash manifest cannot replace identity checks.
            record['input_sha256'][path.name]=digest(path)
            record['integration']['input_sha256'][path.name]=digest(path)
            (run/'integration.json').write_text(json.dumps(record['integration']))
            with self.assertRaisesRegex(ValueError,'differs from offered trace'):
                summarize_run(record,run,8,2)

    def test_aggregation_weights_runs_equally_and_preserves_missingness(self):
        rows=[dict(id='one',block=1,regime='quiet',mode='full',completed=1,value=1,optional=None),
              dict(id='two',block=2,regime='quiet',mode='full',completed=100,value=9,optional=9)]
        metrics={group['metric']:group for group in aggregate(rows)}
        self.assertEqual(metrics['value']['mean_of_runs'],5)
        self.assertAlmostEqual(metrics['value']['between_run_sd'],math.sqrt(32))
        self.assertEqual(metrics['value']['n_planned_runs'],2)
        self.assertIsNone(metrics['optional']['mean_of_runs'])
        self.assertEqual(metrics['optional']['n_available_runs'],1)
        self.assertEqual(metrics['optional']['missing_run_ids'],'one')

    def test_export_visits_every_planned_run_in_order_and_hashes_artifacts(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source,plan=design(root)
            (root/'plan.json').write_text(json.dumps(plan))
            source['plan_sha256']=digest(root/'plan.json')
            (root/'analysis.json').write_text(json.dumps(source))
            visited=[]
            def one(record,run,capacity,phases):
                visited.append(record['id'])
                row={**{key:record[key] for key in IDENTITY},'completed_requests':2,
                     'accepted_nice_lifecycle_skips':0,'value':record['block']}
                lag={**{key:record[key] for key in IDENTITY},'stage':0,'phase':0,'lag_ms':1}
                return row,[lag],{'fixture.csv':'a'*64}
            with patch('summarize_diagnostics.summarize_run',side_effect=one):
                result=export(root/'analysis.json',root/'plan.json',root/'out')
            self.assertEqual(visited,[spec['id'] for spec in plan['runs']])
            self.assertEqual(result['included_runs'],630)
            self.assertEqual(result['regime_mode_groups'],21)
            for name,value in result['artifact_sha256'].items():
                self.assertEqual(digest(root/'out'/name),value)
            groups=read_rows(root/'out'/'diagnostic-groups.csv')
            self.assertEqual({group['n_planned_runs'] for group in groups},{'30'})
            hashes=json.loads((root/'out'/'input-hashes.json').read_text())
            self.assertEqual(len(hashes['run_input_sha256']),630)
            self.assertEqual(hashes['analysis_sha256'],digest(root/'analysis.json'))
            with self.assertRaises(FileExistsError):
                export(root/'analysis.json',root/'plan.json',root/'out')


if __name__=='__main__':unittest.main()
