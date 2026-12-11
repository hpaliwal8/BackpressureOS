"""Overhead evidence tests use synthetic records, never live workloads."""
import copy
import json
from pathlib import Path
import tempfile
import unittest

from analyze_overhead import (analyze_overhead, bpf_profile_summary,
                              exact_observer_accounting, paired_diagnostics,
                              publication_latency, task_cpu_summary)
from test_integration_analysis import control, event, fixture


class AccountingTests(unittest.TestCase):
    def test_exact_observer_cpu_record_includes_declared_interval(self):
        result=exact_observer_accounting('observer_cpu_ns=120000 observer_wall_ns=1000000 observer_samples=4\n')
        self.assertEqual(result['cpu_ns'],120000)
        self.assertEqual(result['cpu_percent_of_observer_wall'],12)
        self.assertEqual(result['cpu_us_per_observation'],30)
        self.assertIsNone(exact_observer_accounting('no final accounting'))
        with self.assertRaises(ValueError):
            exact_observer_accounting('observer_cpu_ns=2 observer_wall_ns=1 observer_samples=1')

    def task_fixture(self):
        observations=[{'tid':str(tid),'start_ticks':str(tid+100)} for tid in (410,411,412)]
        rows=[]
        for time in (10,20,30):
            for tid in (400,410,411,412,420):
                rows.append({'time_ns':str(time),'pid':'400','tid':str(tid),'start_ticks':str(tid+100),
                             'cpu_ns':str(time*2),'runnable_delay_ns':str(time)})
        return rows,observations,[{'source_pid':'400'}]

    def test_observer_inferred_from_unique_nonmain_nonworker(self):
        rows,observations,controls=self.task_fixture()
        result=task_cpu_summary(rows,observations,controls,40)
        self.assertEqual(result['issues'],[])
        self.assertEqual(result['observer']['tid'],420)
        self.assertEqual(result['observer']['cpu_ns_lifetime_lower_bound'],60)
        self.assertEqual(result['observer']['cpu_ns_sampled_delta_lower_bound'],40)
        self.assertAlmostEqual(result['observer']['last_sample_to_observation_end_ms'],.00001)
        self.assertEqual(result['processes'][0]['sum_task_cpu_ns_lifetime_lower_bound'],300)

    def test_observer_ambiguity_and_worker_reuse_not_silently_attributed(self):
        rows,observations,controls=self.task_fixture()
        rows.append(dict(rows[-1],tid='421',start_ticks='521'))
        result=task_cpu_summary(rows,observations,controls,40)
        self.assertIsNone(result['observer'])
        self.assertIn('observer_identity_not_unique',{issue['code'] for issue in result['issues']})
        rows,observations,controls=self.task_fixture()
        rows[1]['start_ticks']='999'
        result=task_cpu_summary(rows,observations,controls,40)
        self.assertIn('task_identity_reused',{issue['code'] for issue in result['issues']})
        self.assertIn('task_worker_identity_mismatch',{issue['code'] for issue in result['issues']})

    def test_bpf_matching_counter_deltas_and_omitted_zeros(self):
        before=[{'id':1,'name':'bpos_running','tag':'aa','type':'struct_ops'},
                {'id':2,'name':'bpos_stopping','tag':'bb','type':'struct_ops','run_time_ns':100,'run_cnt':2}]
        after=[dict(before[0],run_time_ns=1000,run_cnt=10),dict(before[1],run_time_ns=500,run_cnt=6)]
        result=bpf_profile_summary(before,after)
        self.assertEqual(result['issues'],[])
        self.assertEqual(result['sum_run_time_ns_delta'],1400)
        self.assertEqual(result['sum_run_cnt_delta'],14)
        self.assertEqual(result['aggregate_mean_runtime_ns_per_call'],100)

    def test_bpf_disappearing_program_or_counter_regression_rejected(self):
        before=[{'id':1,'name':'bpos_running','tag':'aa','type':'struct_ops','run_time_ns':100,'run_cnt':10}]
        missing=bpf_profile_summary(before,[])
        self.assertIn('bpf_program_set_changed',{issue['code'] for issue in missing['issues']})
        regressed=bpf_profile_summary(before,[dict(before[0],run_time_ns=50)])
        self.assertIn('bpf_runtime_counter_regressed_or_inconsistent',{issue['code'] for issue in regressed['issues']})

    def test_legacy_first_read_uses_backend_bounds(self):
        publications=[control(1),control(2,timestamp=1200_000_000),control(3,timestamp=1300_000_000)]
        events=[event(publications[0]),event(publications[0],1),event(publications[1])]
        begin=int(publications[0]['update_begin_ns'])
        events[1].update(read_begin_ns=str(begin+400),read_ns=str(begin+500))
        result=publication_latency(publications,events)
        self.assertEqual(result['issues'],[])
        self.assertEqual(result['successful_publications'],3)
        self.assertEqual(result['consumed_publications'],2)
        self.assertEqual(result['unobserved_publication_epochs'],[3])
        self.assertEqual(result['first_read_before_backend_return'],1)
        first=result['epochs'][0]
        self.assertEqual(first['first_stage'],1)
        self.assertEqual(first['first_consume_since_update_end_signed_us'],-1.5)
        self.assertEqual(first['visibility_to_first_read_lower_us'],0)
        self.assertEqual(first['visibility_to_first_read_upper_us'],.5)
        self.assertEqual(first['write_bound_source'],'backend')
        self.assertEqual(result['visibility_to_first_read_upper_us']['count'],2)

    def test_kernel_reads_before_readback_use_only_the_write_interval(self):
        p=control()
        begin=int(p['update_begin_ns'])
        p.update(map_publish_begin_ns=str(begin+100),map_publish_end_ns=str(begin+300),map_update_us='.2')
        # The read that starts first can finish second.
        a=dict(event(p,0),read_begin_ns=str(begin+450),read_ns=str(begin+800))
        b=dict(event(p,1),read_begin_ns=str(begin+500),read_ns=str(begin+700))
        result=publication_latency([p],[a,b])
        self.assertEqual(result['issues'],[])
        first,=result['epochs']
        self.assertEqual(first['first_stage'],1)
        self.assertEqual(first['write_bound_source'],'map_publish')
        self.assertEqual(first['visibility_to_first_read_lower_us'],.15)
        self.assertEqual(first['visibility_to_first_read_upper_us'],.6)
        b.update(read_begin_ns=str(begin),read_ns=str(begin+50))
        result=publication_latency([p],[b])
        self.assertEqual(result['epochs'],[])
        self.assertEqual(result['issues'][0]['code'],'consumption_precedes_publication')

    def test_mixed_consumed_tuple_excluded_with_failure(self):
        publication=control()
        sample=event(publication);sample['w_a']='999'
        result=publication_latency([publication],[sample])
        self.assertEqual(result['consumed_publications'],0)
        self.assertIn('consumption_tuple_mismatch',{issue['code'] for issue in result['issues']})


class PairingTests(unittest.TestCase):
    def pair_fixture(self):
        specs=[];records={}
        for block in range(3):
            for diagnostics in (False,True):
                name=f'{block}-{diagnostics}'
                specs.append({'id':name,'block':block,'mode':'full','profile_bpf':False,'diagnostics':diagnostics})
                base=10*(block+1)
                records[name]={'id':name,'usable':True,'manifest_sha256':'same','binary_sha256':{'bin':'a'},
                               'task_cpu_requested':False,'configuration':{'capacity':8,'profile_bpf':False},
                               'metrics':{metric:base*(1.1 if diagnostics else 1) for metric in
                                          ('transition_area_request_ms','drain_elapsed_ms','mean_latency_ms','throughput_per_s')}}
        return specs,records

    def test_three_whole_run_percent_differences(self):
        specs,records=self.pair_fixture()
        result=paired_diagnostics(specs,records,resamples=20000)
        self.assertEqual(result['status'],'complete')
        self.assertEqual(result['planned_pairs'],3)
        for effect in result['effects'].values():
            self.assertEqual(effect['percent']['n_pairs'],3)
            self.assertAlmostEqual(effect['percent']['mean_difference'],10)
            self.assertAlmostEqual(effect['percent']['ci95'][0],10)

    def test_failed_pair_suppresses_all_aggregate_effects(self):
        specs,records=self.pair_fixture()
        records['1-False']['usable']=False
        result=paired_diagnostics(specs,records,resamples=100)
        self.assertEqual(result['status'],'blocked')
        self.assertIsNone(result['effects'])
        self.assertIsNone(result['pairs'])

    def test_profile_sample_is_not_a_diagnostics_pair(self):
        specs,records=self.pair_fixture()
        specs.append({'id':'profile','block':'profile','mode':'full','profile_bpf':True,'diagnostics':False})
        result=paired_diagnostics(specs,records,resamples=100)
        self.assertEqual(result['status'],'complete')
        self.assertEqual(result['planned_pairs'],3)

    def test_changed_binary_or_sampling_confounds_pair(self):
        specs,records=self.pair_fixture()
        records['2-False']['binary_sha256']={'bin':'changed'}
        result=paired_diagnostics(specs,records,resamples=100)
        self.assertIn('paired_work_or_binary_mismatch',{failure['code'] for failure in result['failures']})
        specs,records=self.pair_fixture()
        records['0-False']['task_cpu_requested']=True
        result=paired_diagnostics(specs,records,resamples=100)
        self.assertIn('unmatched_task_cpu_sampling',{failure['code'] for failure in result['failures']})


class OverheadReceiptTests(unittest.TestCase):
    def test_exact_observer_accounting_needs_no_task_polling(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);specs=[]
            for block in range(3):
                for diagnostics in (False,True):
                    name=f'b{block}-{diagnostics}';path=root/name;path.mkdir();fixture(path,'full')
                    receipt=json.loads((path/'verification.json').read_text())
                    receipt['configuration'].update(diagnostics=diagnostics,profile_bpf=False)
                    (path/'verification.json').write_text(json.dumps(receipt))
                    (path/'binary-sha256.json').write_text(json.dumps({'benchmark':'same'}))
                    with (path/'benchmark.log').open('a') as log:
                        log.write('observer_cpu_ns=100000 observer_wall_ns=1000000 observer_samples=4\n')
                    if not diagnostics:(path/'kernel.csv').unlink()
                    specs.append({'id':name,'block':block,'mode':'full','diagnostics':diagnostics,
                                  'profile_bpf':False,'task_cpu':False,'manifest_sha256':receipt['manifest_sha256']})
            (root/'overheadplan.json').write_text(json.dumps({'runs':specs,'comparison':'full diag on-off whole-run'}))
            result=analyze_overhead(root,resamples=100)
            self.assertTrue(result['passed'],result['failures'])
            self.assertEqual(result['diagnostics_comparison']['planned_pairs'],3)
            self.assertTrue(all(run['task_cpu'] is None for run in result['runs']))
            self.assertTrue(all(run['observer_cpu']['measurement']=='terminal_thread_cpu_counter' for run in result['runs']))
            # A missing planned attempt is retained, never replaced by the other pairs.
            (root/specs[0]['id']/'benchmark.log').unlink()
            failed=analyze_overhead(root,resamples=100)
            self.assertFalse(failed['passed'])
            self.assertEqual(failed['failures'][0]['id'],specs[0]['id'])
            self.assertIsNone(failed['diagnostics_comparison']['effects'])


if __name__=='__main__':
    unittest.main()
