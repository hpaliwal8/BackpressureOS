"""Saved-evidence checks: synthetic fixtures only; no workloads or privileges."""
import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from analyze_integration import (analyze_run, check_controls, check_kernel, corroborated_nice_exit, cpu_at,
                                 frames_from_rows, observer_accounting, read_rows, summarize_observations)

MS = 1_000_000
STAGES = ('a', 'b', 'c')


def write_csv(path, rows):
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def control(epoch=1, health='healthy', mode='static', timestamp=1100*MS):
    output = (600, 1000, 1400) if mode == 'static' else (800, 1000, 1200)
    if health != 'healthy' or mode == 'equal':
        output = (1000, 1000, 1000)
    row = {'time_ns':timestamp+MS, 'epoch':epoch,
           'backend':'dry' if mode == 'linux' else 'nice' if mode == 'nice' else 'bpos',
           'run_id':88, 'source_pid':400, 'health':health, 'observed_mono_ns':timestamp,
           'observation_age_ms':1, 'update_begin_ns':timestamp+MS+1000,
           'update_end_ns':timestamp+MS+3000, 'backend_update_us':2,
           'map_update_us':0 if mode in ('linux','nice') else 2,
           'backend_ok':1, 'controller_cpu_ns':epoch*10000}
    for index, stage in enumerate(STAGES):
        row['weight_'+stage] = output[index]
        row['published_'+stage] = output[index] if row['backend'] == 'bpos' else ''
        row['requested_nice_'+stage] = 0 if mode == 'nice' else ''
        row['actual_nice_'+stage] = 0 if mode == 'nice' else ''
    return {key:str(value) for key,value in row.items()}


def event(publication, stage=0):
    timestamp = int(publication['update_end_ns'])+1000
    row = {'read_begin_ns':timestamp,'read_ns':timestamp+10,'start_ns':timestamp+20,
           'stop_ns':timestamp+10020,'slice_ns':100000,'remaining_slice_ns':90000,
           'epoch':publication['epoch'],'updated_mono_ns':publication['update_begin_ns'],
           'tid':410+stage,'stage':stage,'cpu':1,
           'effective_weight':publication['weight_'+STAGES[stage]],
           'reason':0,'custom_enqueue':1,'runnable':1,'present':1}
    for letter in STAGES:
        row['w_'+letter] = publication['weight_'+letter]
    return {key:str(value) for key,value in row.items()}


def fixture(directory, mode='full'):
    """One finite two-phase replay with current observer and acknowledgment schema."""
    path = Path(directory)
    manifest = [dict(id=0,phase=0,offset_ns=0,iterations_a=2,iterations_b=3,iterations_c=4),
                dict(id=1,phase=1,offset_ns=1000*MS,iterations_a=4,iterations_b=2,iterations_c=3)]
    write_csv(path/'manifest.csv',manifest)
    arrivals = [{**row,'intended_ns':1000*MS+row['offset_ns']} for row in manifest]
    arrivals = [{key:row[key] for key in ('id','phase','intended_ns','iterations_a','iterations_b','iterations_c')} for row in arrivals]
    write_csv(path/'requests.arrivals.csv',arrivals)
    write_csv(path/'requests.completions.csv',[{'id':0,'finished_ns':1500*MS},{'id':1,'finished_ns':2500*MS}])
    observations = []
    times = [900,1100,2100,2600]
    for index,timestamp in enumerate(times):
        for stage in range(3):
            observations.append(dict(time_ns=timestamp*MS,run_id=88,healthy=1,done=int(index==3),
                stage=stage,queued=0,held=int(index in (1,2)),worker_state=4 if index==3 else 1 if index==0 else 2,
                os_state=88 if index==3 else 82,tid=410+stage,cpu_ns=(index+1)*10*MS,
                runnable_delay_ns=index*MS,count=min(index,2),compute_cpu_ns=min(index,2)*MS,
                phase=int(index>=2),last_sample_ns=timestamp*MS if index else 0,
                observation_duration_ns=10000,runtime_policy=0 if mode in ('linux','nice') else 7,
                actual_cpu=1,start_ticks=100+stage))
    write_csv(path/'requests.observations.csv',observations)
    controls = [control(index+1,health,mode,timestamp*MS) for index,(health,timestamp) in
                enumerate(zip(('generation_reset','healthy','healthy','terminal'),times))]
    write_csv(path/'weights.csv',controls)
    for stage in range(3):
        write_csv(path/f'requests.stage-{stage}.csv',[
            {'stage':stage,'id':index,'phase':index,'observed_ns':(1100+1000*index)*MS}
            for index in range(2)])
    backend = controls[0]['backend']
    policy = 'Full' if mode in ('linux','nice') else mode.capitalize()
    (path/'controller.log').write_text(
        f'[bpos-controller] mode={policy} backend={backend} interval_ms=20 observation_ttl_ms=250 static=[600, 1000, 1400] frozen=[1.0, 1.0, 1.5]\n'
        f'[bpos-controller] backend={backend} cleanup=ok epoch=5\n'
        '[bpos-controller] ticks=4 cpu_ms=0.050 total_update_us=8.000 csv=weights.csv\n')
    (path/'benchmark.log').write_text('completed=2/2 run_id=88\n')
    state = {'state':'disabled','ops':None} if mode in ('linux','nice') else {'state':'enabled','ops':'bpos'}
    (path/'state.jsonl').write_text(json.dumps({'mono_ns':1000*MS,**state})+'\n')
    use_bpos = mode not in ('linux','nice')
    commands = [['/target/bpos-benchmark','--require-controller']+(['--sched-ext'] if use_bpos else [])]
    receipt = {'mode':mode,'passed':True,'error':None,'cleanup_passed':True,'benchmark_exit':0,'controller_exit':0,
               'loader_exit':0 if use_bpos else None,'observation_end_ns':2700*MS,'commands':commands,
               'schedstats_during':'0','manifest_sha256':hashlib.sha256((path/'manifest.csv').read_bytes()).hexdigest(),
               'configuration':{'capacity':8,'worker_cpu':1,'static':'600,1000,1400','frozen':'1,1,1.5','diagnostics':use_bpos}}
    (path/'verification.json').write_text(json.dumps(receipt))
    if use_bpos:
        events = [event(publication,stage) for publication in controls[1:3] for stage in range(3)]
        write_csv(path/'kernel.csv',events)
        (path/'loader.log').write_text('enqueue_callbacks=6 running_callbacks=6 dispatch_callbacks=6 moved=6 stopping_callbacks=6 event_drops=0 storage_failures=0 bypass_running=0\n')
    return path


def nice_exit_fixture():
    """A final computation between observation and the nice apply interval."""
    publication=control(mode='nice')
    publication['actual_nice_a']=''
    rows=[]
    for index,timestamp in enumerate((1100*MS,1120*MS,1140*MS)):
        for stage in range(3):
            rows.append(dict(time_ns=timestamp,run_id=88,healthy=1,done=int(index==2),
                stage=stage,queued=0,held=int(index==0),worker_state=2 if index==0 else 4,
                os_state=82 if index==0 else 88,tid=410+stage,start_ticks=100+stage,
                cpu_ns=(100+min(index,1))*MS,runnable_delay_ns=min(index,1)*MS,
                count=9 if index==0 else 10,compute_cpu_ns=(90+min(index,1))*MS,
                phase=5,last_sample_ns=1090*MS if index==0 else 1100*MS+500000,
                runtime_policy=0,actual_cpu=1))
    return publication,frames_from_rows(rows)


class IntegrationTests(unittest.TestCase):
    def test_observer_cpu_is_optional_and_validated(self):
        self.assertIsNone(observer_accounting('legacy benchmark log'))
        result=observer_accounting('observer_cpu_ns=1000000 observer_wall_ns=10000000 observer_samples=4')
        self.assertEqual(result['cpu_ms'],1)
        self.assertEqual(result['cpu_percent_of_observed_span'],10)
        for text in ('observer_cpu_ns=2 observer_wall_ns=1 observer_samples=1',
                     'observer_cpu_ns=1 observer_wall_ns=2 observer_samples=0',
                     'observer_cpu_ns=invalid'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                observer_accounting(text)

    def mutate(self, name, change, mode='full'):
        with tempfile.TemporaryDirectory() as directory:
            path = fixture(directory,mode)
            rows = read_rows(path/name)
            change(rows)
            write_csv(path/name,rows)
            return analyze_run(path)

    def assert_issue(self, result, code):
        self.assertFalse(result['passed'])
        self.assertFalse(result['full_integration_verified'])
        self.assertIn(code,[issue['code'] for issue in result['issues']])

    def test_all_seven_modes_verify_current_evidence(self):
        for mode in ('linux','equal','static','cost','frozen','full','nice'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                result = analyze_run(fixture(directory,mode))
                self.assertTrue(result['passed'],result['issues'])
                self.assertTrue(result['full_integration_verified'],result['limitations'])
                self.assertTrue(result['observer']['positive_runnable_delay_observed_each_stage'])
                self.assertEqual(result['observer']['sched_schedstats_setting'],'0')
                self.assertIn('p95',result['backend_update_us'])
                self.assertEqual(result['controller_tick_gap_ms']['count'],3)

    def test_static_qualified_weights_and_equal_startup(self):
        rows = [control(1,'generation_reset'),control(2,timestamp=1200*MS),control(3,'terminal',timestamp=1300*MS)]
        self.assertEqual(check_controls(rows,'static',(600,1000,1400)),[])
        rows[1]['weight_a']='601'
        codes = {issue['code'] for issue in check_controls(rows,'static',(600,1000,1400))}
        self.assertIn('static_weights_changed',codes)
        rows[0]['weight_a']='999'
        self.assertIn('fallback_not_equal',{issue['code'] for issue in check_controls(rows,'static',(600,1000,1400))})

    def test_mixed_kernel_tuple_rejected(self):
        result=self.mutate('kernel.csv',lambda rows:rows[0].update(updated_mono_ns=str(int(rows[0]['updated_mono_ns'])+1)))
        self.assert_issue(result,'mixed_kernel_tuple')

    def test_lost_kernel_event_rejected(self):
        self.assert_issue(self.mutate('kernel.csv',lambda rows:rows.pop()),'incomplete_kernel_diagnostics')

    def test_wrong_kernel_attribution_and_effective_weight(self):
        self.assert_issue(self.mutate('kernel.csv',lambda rows:rows[0].update(tid='411')),'kernel_worker_attribution')
        self.assert_issue(self.mutate('kernel.csv',lambda rows:rows[0].update(effective_weight='1001')),'kernel_effective_weight')

    def test_no_sched_ext_in_linux_shadow(self):
        self.assert_issue(self.mutate('requests.observations.csv',lambda rows:rows[0].update(runtime_policy='7'),'linux'),'wrong_worker_policy')

    def test_reused_worker_identity_rejected(self):
        self.assert_issue(self.mutate('requests.observations.csv',lambda rows:rows[3].update(start_ticks='999')),'worker_identity_changed')

    def test_nice_readback_must_match(self):
        self.assert_issue(self.mutate('weights.csv',lambda rows:rows[1].update(actual_nice_a='1'),'nice'),'nice_readback_mismatch')

    def test_nice_exit_skip_records_absence_without_inventing_readback(self):
        publication,frames=nice_exit_fixture()
        result=corroborated_nice_exit(publication,0,frames,10,1,complete_run=True)
        self.assertIsNotNone(result)
        self.assertIsNone(result['actual_nice'])
        self.assertEqual(result['reason'],'exit corroborated; no readback measured')
        self.assertEqual(result['final_computation_relation_to_update'],'before_begin')
        self.assertEqual(result['subsequent_finished_frames'],2)
        for _,_,frame in frames[1:]:
            frame[0]['last_sample_ns']=int(publication['update_begin_ns'])+1
        result=corroborated_nice_exit(publication,0,frames,10,1,complete_run=True)
        self.assertEqual(result['final_computation_relation_to_update'],'during_update')
        for _,_,frame in frames[1:]:
            frame[0]['last_sample_ns']=int(publication['update_end_ns'])+1
        self.assertIsNone(corroborated_nice_exit(publication,0,frames,10,1,complete_run=True))

    def test_nice_exit_allows_final_output_wait_with_completed_count(self):
        publication,frames=nice_exit_fixture()
        frames[0][2][0].update(count=10,worker_state=3,last_sample_ns=1090*MS)
        for _,_,frame in frames[1:]:
            frame[0]['last_sample_ns']=1090*MS
        self.assertIsNotNone(corroborated_nice_exit(publication,0,frames,10,1,complete_run=True))
        frames[0][2][0]['last_sample_ns']-=1
        self.assertIsNone(corroborated_nice_exit(publication,0,frames,10,1,complete_run=True))

    def test_nice_exit_can_be_confirmed_after_an_intervening_active_sample(self):
        publication,frames=nice_exit_fixture()
        frames[0][2][0]['count']=7
        active={stage:{**row,'count':9} for stage,row in frames[0][2].items()}
        frames.insert(1,(88,1110*MS,active))
        publication['update_end_ns']=str(1121*MS)
        proof=corroborated_nice_exit(publication,0,frames,10,1,complete_run=True)
        self.assertIsNotNone(proof)
        self.assertEqual(proof['confirmed_observation_ns'],1120*MS)
        publication['update_end_ns']=str(1119*MS)
        self.assertIsNone(corroborated_nice_exit(publication,0,frames,10,1,complete_run=True))

    def test_nice_exit_rejects_missing_or_ambiguous_completion_evidence(self):
        changes=[
            ('next_active',1,'worker_state',2),('next_unhealthy',1,'healthy',0),
            ('next_not_final',1,'count',9),('next_held',1,'held',1),('next_queued',1,'queued',1),
            ('next_tid_reused',1,'tid',999),('next_start_reused',1,'start_ticks',999),
            ('next_policy',1,'runtime_policy',7),('next_cpu',1,'actual_cpu',2),
            ('next_os_live',1,'os_state',82),('later_active',2,'worker_state',2),
            ('later_unhealthy',2,'healthy',0),('later_cpu_counter',2,'cpu_ns',999999999),
            ('later_count',2,'count',9),('later_identity',2,'start_ticks',999),
            ('old_zero_tid',0,'tid',0),('old_zero_start',0,'start_ticks',0),
            ('old_startup',0,'worker_state',0),('old_finished',0,'worker_state',4),
            ('old_early_count',0,'count',8),('old_policy',0,'runtime_policy',7),
            ('old_cpu',0,'actual_cpu',2),('old_unhealthy',0,'healthy',0),
            ('old_future_computation',0,'last_sample_ns',1102*MS),
            ('final_before_old_observation',1,'last_sample_ns',1099*MS),
        ]
        for name,index,key,value in changes:
            with self.subTest(name=name):
                publication,frames=nice_exit_fixture()
                frames[index][2][0][key]=value
                self.assertIsNone(corroborated_nice_exit(publication,0,frames,10,1,complete_run=True))
        for change in ('no_next','wrong_generation','too_late'):
            with self.subTest(change=change):
                publication,frames=nice_exit_fixture()
                if change=='no_next':frames=frames[:1]
                elif change=='wrong_generation':frames[1]=(99,frames[1][1],frames[1][2])
                else:frames[1]=(88,int(publication['update_end_ns'])+250*MS+1,frames[1][2])
                self.assertIsNone(corroborated_nice_exit(publication,0,frames,10,1,complete_run=True))

    def test_nice_exit_requires_successful_fresh_apply_and_complete_run(self):
        for key,value in (('backend_ok','0'),('health','observation_expired'),('backend','dry'),
                          ('requested_nice_a',''),('requested_nice_a','20'),
                          ('actual_nice_a','0'),('time_ns',str(1400*MS))):
            with self.subTest(key=key,value=value):
                publication,frames=nice_exit_fixture()
                publication[key]=value
                self.assertIsNone(corroborated_nice_exit(publication,0,frames,10,1,complete_run=True))
        publication,frames=nice_exit_fixture()
        self.assertIsNone(corroborated_nice_exit(publication,0,frames,10,1))
        publication['health']='cold_start'
        self.assertIsNotNone(corroborated_nice_exit(publication,0,frames,10,1,complete_run=True))

    def test_nice_exit_is_narrowly_applied_by_complete_run_analysis(self):
        with tempfile.TemporaryDirectory() as directory:
            path=fixture(directory,'nice')
            rows=read_rows(path/'weights.csv')
            rows[2]['actual_nice_a']=''
            rows[-1]=control(4,'terminal','nice',2200*MS)
            write_csv(path/'weights.csv',rows)
            rows=read_rows(path/'requests.observations.csv')
            rows[6].update(count='1',compute_cpu_ns=str(MS))
            for row in rows[-3:]:
                row.update(time_ns=str(2200*MS),last_sample_ns=str(2200*MS))
            rows[-3]['last_sample_ns']=str(2100*MS+500000)
            write_csv(path/'requests.observations.csv',rows)
            rows=read_rows(path/'requests.completions.csv')
            rows[-1]['finished_ns']=str(2150*MS)
            write_csv(path/'requests.completions.csv',rows)
            result=analyze_run(path)
            self.assertTrue(result['passed'],result['issues'])
            self.assertEqual(len(result['nice_lifecycle_skips']),1)
            self.assertIsNone(result['nice_lifecycle_skips'][0]['actual_nice'])
            receipt=json.loads((path/'verification.json').read_text())
            receipt['commands'][0].remove('--require-controller')
            (path/'verification.json').write_text(json.dumps(receipt))
            self.assert_issue(analyze_run(path),'nice_identity_or_readback_missing')

    def test_nice_missing_readback_while_active_still_fails(self):
        result=self.mutate('weights.csv',lambda rows:rows[1].update(actual_nice_a=''),'nice')
        self.assert_issue(result,'nice_identity_or_readback_missing')
        self.assertEqual(result['nice_lifecycle_skips'],[])

    def test_missing_stage_phase_and_counter_regression_rejected(self):
        self.assert_issue(self.mutate('requests.stage-1.csv',lambda rows:rows.pop()),'incomplete_stage_phase_sequence')
        self.assert_issue(self.mutate('requests.observations.csv',lambda rows:rows[-1].update(cpu_ns='0')),'observation_counter_regressed')

    def test_unhealthy_observation_cannot_qualify_control(self):
        self.assert_issue(self.mutate('requests.observations.csv',lambda rows:[row.update(healthy='0') for row in rows[3:6]]),'controller_observation_not_verified')

    def test_legacy_without_runtime_identity_and_ack_is_not_full_proof(self):
        with tempfile.TemporaryDirectory() as directory:
            path = fixture(directory,'linux')
            rows=read_rows(path/'requests.observations.csv')
            for row in rows:
                for key in ('runtime_policy','actual_cpu','start_ticks'):
                    del row[key]
            write_csv(path/'requests.observations.csv',rows)
            receipt=json.loads((path/'verification.json').read_text())
            receipt['commands'][0].remove('--require-controller')
            (path/'verification.json').write_text(json.dumps(receipt))
            result=analyze_run(path)
            self.assertTrue(result['passed'],result['issues'])
            self.assertFalse(result['full_integration_verified'])
            self.assertGreaterEqual(len(result['limitations']),3)

    def test_absent_initial_epoch_collision_and_final_withdrawal(self):
        publications=[control(1),control(2,timestamp=1200*MS)]
        initial=event(publications[0])
        initial.update(present='0',updated_mono_ns='0',reason='3',effective_weight='1000',
                       read_begin_ns=str(int(publications[0]['update_begin_ns'])-100),
                       read_ns=str(int(publications[0]['update_begin_ns'])-10))
        final=event(publications[1])
        final.update(present='0',epoch='3',updated_mono_ns='0',reason='3',effective_weight='1000')
        for row in (initial,final):
            row.update(w_a='1000',w_b='1000',w_c='1000')
        self.assertEqual(check_kernel([initial,event(publications[0]),final],publications,{410:0},1),[])
        final['epoch']='4'
        self.assertIn('unknown_absent_publication',{issue['code'] for issue in check_kernel([final],publications,{410:0},1)})

    def test_sampled_dwell_clips_carry_in_and_excludes_future(self):
        rows=[]
        for timestamp in (0,10,20):
            for stage in range(3):
                rows.append(dict(time_ns=timestamp,run_id=1,stage=stage,queued=2 if timestamp==0 else 0,
                                 held=0,worker_state=2,os_state=82 if stage<(2 if timestamp==0 else 1) else 83,
                                 tid=410+stage,healthy=1,cpu_ns=timestamp,runnable_delay_ns=timestamp,
                                 compute_cpu_ns=timestamp,count=1,observation_duration_ns=1))
        result=summarize_observations(rows,2,5,15)
        self.assertEqual(result['sampled_runnable_count_dwell_ns'],{2:5,1:5})
        self.assertEqual(result['simultaneous_runnable_max'],2)
        self.assertEqual(result['queues'][0]['max'],2)
        self.assertEqual(result['queues'][0]['sampled_full_ns'],5)
        self.assertEqual(result['sampled_interval_covered_ns'],10)

    def test_frames_and_interpolation_reject_missing_coverage(self):
        self.assertEqual(cpu_at([(10,0),(20,4),(30,8)],15),2)
        self.assertIsNone(cpu_at([(10,0),(20,4)],9))
        with self.assertRaisesRegex(ValueError,'incomplete'):
            frames_from_rows([{'run_id':1,'time_ns':1,'stage':0}])
        with self.assertRaisesRegex(ValueError,'duplicate'):
            frames_from_rows([{'run_id':1,'time_ns':1,'stage':0}]*2)


if __name__=='__main__':
    unittest.main()
