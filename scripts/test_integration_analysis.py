"""Saved-evidence checks: synthetic fixtures only; no workloads or privileges."""
import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from analyze_integration import (adaptive_policy_replay, analyze_run, check_controls, check_kernel,
                                 corroborated_nice_exit, cpu_at, frames_from_rows, nice_for_weight,
                                 observer_accounting, read_rows, startup_qualification_issues,
                                 summarize_observations)
from analyze_pipeline import FINAL_FIELDS, verify_metric_input_hashes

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
        row['queued_'+stage] = 0
        row['held_'+stage] = int(health == 'healthy')
        row['sample_age_'+stage+'_ms'] = 'NaN' if health == 'generation_reset' else 1
        row['weight_'+stage] = output[index]
        row['published_'+stage] = output[index] if row['backend'] == 'bpos' else ''
        priority = ((1, 0, -1)[index] if health == 'healthy' else 0) if mode == 'nice' else ''
        row['requested_nice_'+stage] = priority
        row['actual_nice_'+stage] = priority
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


def fixture_control(epoch, health, mode, timestamp):
    row = control(epoch, health, mode, timestamp)
    # Healthy producer costs are 1, 2, 3 ms. All held counts are one,
    # so only stage C receives the 1 + 1/9 downstream pressure multiplier.
    decisions = {'cost': [(633,1000,1367),(575,1000,1425)],
                 'frozen': [(559,853,1588),(490,830,1680)],
                 'full': [(613,961,1426),(553,955,1492)]}
    row.update(estimator_ns=row['time_ns'], tick_start_ns=row['time_ns'],
               map_publish_begin_ns=row['update_begin_ns'] if row['backend']=='bpos' else '',
               map_publish_end_ns=row['update_end_ns'] if row['backend']=='bpos' else '')
    if health == 'healthy' and mode not in ('equal','static'):
        output = decisions.get(mode, decisions['full'])[epoch-2]
        for letter, value in zip(STAGES, output):
            row['weight_'+letter] = str(value)
            if row['backend'] == 'bpos':
                row['published_'+letter] = str(value)
            if mode == 'nice':
                row['actual_nice_'+letter] = row['requested_nice_'+letter] = str(nice_for_weight(value))
    return row


def fixture(directory, mode='full'):
    """One finite two-phase replay with current observer and acknowledgment schema."""
    path = Path(directory)
    manifest = [dict(id=0,phase=0,offset_ns=0,iterations_a=2,iterations_b=3,iterations_c=4),
                dict(id=1,phase=1,offset_ns=1000*MS,iterations_a=4,iterations_b=2,iterations_c=3)]
    write_csv(path/'manifest.csv',manifest)
    arrivals = [{**row,'intended_ns':1000*MS+row['offset_ns']} for row in manifest]
    arrivals = [{key:row[key] for key in ('id','phase','intended_ns','iterations_a','iterations_b','iterations_c')} for row in arrivals]
    write_csv(path/'requests.arrivals.csv',arrivals)
    completions = [{'id':0,'finished_ns':1100*MS},{'id':1,'finished_ns':2100*MS}]
    write_csv(path/'requests.completions.csv',completions)
    final = [a | c | {'latency_ms':100} for a,c in zip(arrivals, completions)]
    write_csv(path/'requests.csv',[{k:r[k] for k in FINAL_FIELDS} for r in final])
    observations = []
    times = [900,1100,2100,2600]
    for index,timestamp in enumerate(times):
        for stage in range(3):
            observations.append(dict(time_ns=timestamp*MS,run_id=88,healthy=1,done=int(index==3),
                stage=stage,queued=0,held=int(index in (1,2)),worker_state=4 if index==3 else 1 if index==0 else 2,
                os_state=88 if index==3 else 82,tid=410+stage,cpu_ns=(index+1)*10*MS,
                runnable_delay_ns=index*MS,count=min(index,2),compute_cpu_ns=min(index,2)*(stage+1)*MS,
                phase=int(index>=2),last_sample_ns=(times[min(index,2)] if stage==2 else timestamp)*MS if index else 0,
                observation_duration_ns=10000,runtime_policy=0 if mode in ('linux','nice') else 7,
                actual_cpu=1,start_ticks=100+stage))
    write_csv(path/'requests.observations.csv',observations)
    controls = [fixture_control(index+1,health,mode,timestamp*MS) for index,(health,timestamp) in
                enumerate(zip(('generation_reset','healthy','healthy','terminal'),times))]
    controls[-1]['sample_age_c_ms'] = '501'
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
    def test_final_controller_counters_enclose_the_ticks(self):
        for cpu, wall in ((30_000, 2_000_000_000), (50_000, 1_000_000)):
            with self.subTest(cpu=cpu, wall=wall), tempfile.TemporaryDirectory() as directory:
                path = fixture(directory)
                log = path/'controller.log'
                log.write_text(log.read_text().replace('cpu_ms=0.050', f'cpu_ms={cpu/1e6:.3f}')
                               .replace(' csv=', f' cpu_ns={cpu} wall_ns={wall} csv='))
                self.assertIn('controller_accounting_shorter_than_recorded_ticks',
                              [issue['code'] for issue in analyze_run(path)['issues']])

    def test_reported_health_requires_mode_specific_stage_evidence(self):
        def short_samples(rows):
            for row in rows:
                if row['stage']=='0':
                    row['compute_cpu_ns'] = str(99 * int(row['count']))
        for mode in ('cost','frozen','full','nice','linux','static','equal'):
            with self.subTest(mode=mode):
                result = self.mutate('requests.observations.csv',short_samples,mode)
                if mode in ('static','equal'):
                    self.assertTrue(result['full_integration_verified'], result['issues'])
                else:
                    self.assert_issue(result,'controller_startup_qualification_mismatch')

    def test_startup_only_commits_accepted_snapshots_and_resets_per_generation(self):
        frames = {}
        controls = []
        def tick(at, count, cpu_a, health, run=1):
            frames[run,at] = [dict(count=count,compute_cpu_ns=cpu_a if stage==0 else count*1000)
                              for stage in range(3)]
            if health:
                controls.append(dict(epoch=len(controls)+1,run_id=run,source_pid=5,observed_mono_ns=at,health=health))
        tick(10,0,0,'generation_reset')
        tick(20,1,100,None)                    # producer frame never consumed
        tick(30,2,200,'observation_expired')   # acquired but rejected at actuation
        tick(40,3,200,'cold_start')            # stage A's consumed average is below 100 ns
        tick(50,4,300,'healthy')               # first accepted A sample (exact lower limit)
        tick(50,4,300,'healthy')
        tick(60,20,9000,'generation_reset',run=2)
        tick(70,21,9099,'cold_start',run=2)
        tick(80,22,6099,'counter_reset',run=2)
        tick(90,23,60_000_006_099,'healthy',run=2)  # exact upper limit
        self.assertEqual(startup_qualification_issues(controls,frames,'full'),[])
        for epoch in (3,7):
            changed = [dict(row) for row in controls]
            changed[epoch-1]['health']='healthy'
            issues = startup_qualification_issues(changed,frames,'full')
            self.assertEqual([(issue['epoch'],issue['unqualified_stages']) for issue in issues],[(epoch,[0])])
        for epoch, health in [(1,'counter_reset'), (5,'counter_reset'), (5,'generation_reset'), (8,'healthy')]:
            changed = [dict(row) for row in controls]
            changed[epoch-1]['health'] = health
            issues = startup_qualification_issues(changed,frames,'full')
            self.assertIn((epoch,'controller_startup_reset_mismatch'),
                          [(issue['epoch'],issue['code']) for issue in issues])
        # A different frame may carry new source start ticks which are
        # unavailable in the controller CSV even when visible identifiers match.
        changed = [dict(row) for row in controls[:4]]
        changed[-1]['health'] = 'generation_reset'
        self.assertEqual(startup_qualification_issues(changed,frames,'full'),[])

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

    def test_completion_evidence_required_before_scoring(self):
        for fault in ('journal', 'journal_and_table', 'missing_table', 'terminal_count',
                      'missing_terminal', 'different_work'):
            with self.subTest(fault=fault), tempfile.TemporaryDirectory() as directory:
                path = fixture(directory)
                table = path/'requests.csv'
                observations = path/'requests.observations.csv'
                if fault in ('journal', 'journal_and_table'):
                    files = [path/'requests.completions.csv']
                    if fault == 'journal_and_table':
                        files.append(table)
                    for file in files:
                        rows = read_rows(file)
                        rows[1]['finished_ns'] = str(2110*MS)
                        if file == table:
                            rows[1]['latency_ms'] = '110'
                        write_csv(file, rows)
                elif fault == 'missing_table':
                    table.unlink()
                elif fault == 'different_work':
                    rows = read_rows(table)
                    rows[1]['iterations_b'] = '900'
                    write_csv(table, rows)
                else:
                    rows = read_rows(observations)
                    if fault == 'missing_terminal':
                        rows = rows[:-3]
                    else:
                        rows[-3]['count'] = '1'
                    write_csv(observations, rows)
                result = analyze_run(path)
                self.assert_issue(result, 'trace_not_complete')
                self.assertIsNone(result['completion']['primary'])
                self.assertIsNone(result['completion']['secondary'])
                code = ('missing_terminal_completion_observation' if fault == 'missing_terminal'
                        else 'invalid_completion_evidence')
                self.assertIn(code, [issue['code'] for issue in result['completion']['issues']])
                if fault == 'journal_and_table':
                    self.assertIn('stage C counter', result['completion']['issues'][0]['detail'])

    def test_revision_three_freezes_all_score_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            path = fixture(directory, 'linux')
            receipt = json.loads((path/'verification.json').read_text()) | {'measurement_revision':3}
            (path/'verification.json').write_text(json.dumps(receipt))
            write_csv(path/'requests.admissions.csv',
                      [dict(id=i, attempted_ns=t*MS, admitted_ns=t*MS) for i,t in enumerate((1000,2000))])
            log = path/'controller.log'
            log.write_text(log.read_text().replace(' csv=', ' cpu_ns=50000 wall_ns=2000000000 csv='))
            report = analyze_run(path)
            self.assertTrue(report['passed'], report['issues'])
            hashes = report['completion']['input_sha256']
            def digest(file):
                return hashlib.sha256(file.read_bytes()).hexdigest()
            verify_metric_input_hashes(path, receipt, hashes, digest)
            for key, name in [('requests', 'requests.csv'), ('observations', 'requests.observations.csv')]:
                self.assertEqual(hashes[key], report['input_sha256'][name])
                with self.assertRaisesRegex(ValueError, 'incorrect set'):
                    verify_metric_input_hashes(path, receipt, {k:v for k,v in hashes.items() if k != key}, digest)

    def test_all_seven_modes_verify_current_evidence(self):
        for mode in ('linux','equal','static','cost','frozen','full','nice'):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                result = analyze_run(fixture(directory,mode))
                self.assertTrue(result['passed'],result['issues'])
                self.assertTrue(result['full_integration_verified'],result['limitations'])
                replay = result['adaptive_policy_replay']
                if mode not in ('equal', 'static'):
                    self.assertEqual((replay['clock'], replay['healthy_ticks_checked'],
                                      replay['max_component_interval_width']), ('exact', 2, 0))
                self.assertTrue(result['observer']['positive_runnable_delay_observed_each_stage'])
                self.assertEqual(result['observer']['sched_schedstats_setting'],'0')
                self.assertIn('p95',result['backend_update_us'])
                self.assertEqual(result['controller_tick_gap_ms']['count'],3)

    def test_constant_full_policy_is_rejected_even_if_the_kernel_reports_the_same_weights(self):
        with tempfile.TemporaryDirectory() as directory:
            path = fixture(directory)
            for name, fields in [('weights.csv', [prefix + s for s in STAGES for prefix in ('weight_', 'published_')]),
                                 ('kernel.csv', ['w_a','w_b','w_c','effective_weight'])]:
                rows = read_rows(path/name)
                for row in rows:
                    row.update(dict.fromkeys(fields, '1000'))
                write_csv(path/name, rows)
            for clock in ('exact', 'bounded'):
                with self.subTest(clock=clock):
                    result = analyze_run(path)
                    self.assertEqual([i['code'] for i in result['issues']], ['adaptive_policy_weight_mismatch'])
                    self.assertFalse(result['full_integration_verified'])
                    self.assertEqual(result['adaptive_policy_replay']['clock'], clock)
                    self.assertEqual(result['adaptive_policy_replay']['mismatched_ticks'], 2)
                if clock == 'exact':
                    rows = read_rows(path/'weights.csv')
                    for row in rows:
                        del row['estimator_ns']
                    write_csv(path/'weights.csv', rows)

    def test_exact_estimator_clock_and_one_unit_quantization_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = fixture(directory, 'cost')
            controls = read_rows(path/'weights.csv')
            frames = {(run, time): frame for run, time, frame in
                      frames_from_rows(read_rows(path/'requests.observations.csv'))}
            def replay(rows):
                return adaptive_policy_replay(rows, frames, 'cost', 8, [1, 1, 1.5])

            controls[1].update(weight_a='634', weight_b='999')
            report, issues = replay(controls)
            self.assertEqual(report['mismatched_ticks'], 1)
            self.assertEqual(issues[0]['expected_component_bounds'], [(633,633),(1000,1000),(1367,1367)])
            controls[1]['estimator_ns'] = str(int(controls[1]['update_begin_ns']) + 1)
            self.assertEqual(replay(controls)[1][0]['code'], 'invalid_estimator_clock')
            for row in controls:
                del row['tick_start_ns'], row['estimator_ns']
            self.assertEqual(replay(controls)[0]['clock'], 'unavailable')

    def test_cold_start_costs_survive_rejected_snapshot_and_equal_publication(self):
        frames, controls = {}, []
        def tick(ms, health, counts, cpus, output, published_ms=None):
            now = ms * MS
            frames[1,now] = [dict(count=n,compute_cpu_ns=c*MS,queued=0,held=0)
                             for n,c in zip(counts,cpus)]
            controls.append(dict(epoch=len(controls)+1, run_id=1, health=health, observed_mono_ns=now,
                                 tick_start_ns=now-100, estimator_ns=now, update_begin_ns=now,
                                 map_publish_begin_ns=(published_ms or ms)*MS,
                                 **dict(zip(('weight_a','weight_b','weight_c'),output))))

        equal = [1000]*3
        tick(10, 'generation_reset', [0,0,0], [0,0,0], equal)
        tick(20, 'cold_start', [1,1,0], [2,3,0], equal)
        tick(70, 'observation_expired', [1,1,1], [2,3,9], equal, published_ms=100)
        tick(120, 'healthy', [1,1,1], [2,3,4], [949,1000,1051])
        tick(140, 'healthy', [2,1,1], [6,3,4], [955,979,1066])
        report, issues = adaptive_policy_replay(controls, frames, 'cost', 8, [1,1,1])
        self.assertEqual(issues, [])
        self.assertEqual(report['healthy_ticks_checked'], 2)

    def test_removing_exact_clock_from_new_receipt_fails_integration(self):
        with tempfile.TemporaryDirectory() as directory:
            path = fixture(directory)
            receipt = json.loads((path/'verification.json').read_text())
            (path/'verification.json').write_text(json.dumps({**receipt, 'measurement_revision':2}))
            controls = read_rows(path/'weights.csv')
            for row in controls:
                del row['estimator_ns']
            write_csv(path/'weights.csv', controls)
            self.assert_issue(analyze_run(path), 'required_estimator_clock_missing')

    def test_static_qualified_weights_and_equal_startup(self):
        rows = [control(1,'generation_reset'),control(2,timestamp=1200*MS),control(3,'terminal',timestamp=1300*MS)]
        self.assertEqual(check_controls(rows,'static',(600,1000,1400)),[])
        rows[1]['weight_a']='601'
        codes = {issue['code'] for issue in check_controls(rows,'static',(600,1000,1400))}
        self.assertIn('static_weights_changed',codes)
        rows[0]['weight_a']='999'
        self.assertIn('fallback_not_equal',{issue['code'] for issue in check_controls(rows,'static',(600,1000,1400))})

    def test_controller_inputs_must_match_the_referenced_frame(self):
        for field, value in [('queued_a','1'), ('held_b','0'), ('sample_age_c_ms','NaN')]:
            with self.subTest(field=field):
                result = self.mutate('weights.csv',lambda rows:rows[1].update({field:value}))
                self.assert_issue(result, 'controller_snapshot_input_mismatch')

    def test_controller_period_and_expiry_must_match_the_protocol(self):
        for old, new in [('interval_ms=20','interval_ms=50'),
                         ('observation_ttl_ms=250','observation_ttl_ms=1000'),
                         ('observation_ttl_ms=250','')]:
            with self.subTest(setting=old,new=new), tempfile.TemporaryDirectory() as directory:
                path = fixture(directory)
                log = path/'controller.log'
                log.write_text(log.read_text().replace(old,new))
                self.assert_issue(analyze_run(path),'controller_timing_configuration_mismatch')

    def test_transition_must_belong_to_the_leader_during_its_lifetime(self):
        with tempfile.TemporaryDirectory() as directory:
            path = fixture(directory)
            for name in ('manifest.csv','requests.arrivals.csv','requests.csv'):
                rows = read_rows(path/name)
                rows[1]['phase'] = '0'
                write_csv(path/name,rows)
            receipt = path/'verification.json'
            data = json.loads(receipt.read_text())
            data['manifest_sha256'] = hashlib.sha256((path/'manifest.csv').read_bytes()).hexdigest()
            receipt.write_text(json.dumps(data))
            for stage in range(3):
                journal = path/f'requests.stage-{stage}.csv'
                write_csv(journal,read_rows(journal)[:1])
            self.assertTrue(analyze_run(path)['passed'])
            original = read_rows(journal)[0]
            for change in [dict(id='1',observed_ns=str(2100*MS)),dict(observed_ns=str(1500*MS+1))]:
                write_csv(journal,[{**original,**change}])
                self.assert_issue(analyze_run(path),'stage_transition_invalid')

    def test_observation_must_be_fresh_at_actuation(self):
        def delay_update(rows, age_ns):
            row = rows[1]
            begin = int(row['observed_mono_ns']) + age_ns
            row.update(update_begin_ns=str(begin), update_end_ns=str(begin + 2000))

        result = self.mutate('weights.csv', lambda rows: delay_update(rows, 250 * MS), 'nice')
        self.assertTrue(result['full_integration_verified'], result['issues'])
        result = self.mutate('weights.csv', lambda rows: delay_update(rows, 250 * MS + 1), 'nice')
        self.assert_issue(result, 'observation_expired_at_actuation')

    def test_bpf_actuation_uses_map_start_when_recorded(self):
        for health in ('healthy','cold_start','generation_reset','counter_reset','terminal','observation_expired'):
            for offset in (0,1):
                row=control(mode='full',health=health)
                observed=int(row['observed_mono_ns'])
                begin=observed+249*MS
                submit=observed+250*MS+offset
                end=submit+2000
                row.update(tick_start_ns=str(begin-1000),update_begin_ns=str(begin),update_end_ns=str(end),
                           map_publish_begin_ns=str(submit),map_publish_end_ns=str(end),
                           backend_update_us=str((end-begin)/1000))
                for at in (begin,submit):
                    row.update(time_ns=str(at),observation_age_ms=str((at-observed)/MS))
                    with self.subTest(health=health,offset=offset,age_clock=at):
                        codes=[issue['code'] for issue in check_controls([row],'full')]
                        if health=='observation_expired':
                            expected=[] if offset and at==submit else ['incorrect_observation_fallback']
                        else:
                            expected=['observation_expired_at_actuation'] if offset else []
                        self.assertEqual(codes,expected)
        invalid_tick=row | {'tick_start_ns':str(begin+1)}
        self.assertIn('invalid_controller_tick_start',[issue['code'] for issue in check_controls([invalid_tick],'full')])
        legacy=control(mode='full')
        legacy.update(update_begin_ns=str(observed+250*MS),update_end_ns=str(observed+250*MS+2000))
        self.assertEqual(check_controls([legacy],'full'),[])

    def test_trusted_snapshot_must_exist_by_decision_and_backend_entry(self):
        for health in ('healthy','generation_reset','counter_reset','cold_start','terminal'):
            base = control(health=health,mode='full')
            begin = int(base['update_begin_ns'])
            # Cover both older decision timestamps and the new BPF age clock.
            for decision in (begin-10,begin+10):
                submit = begin+10
                row = {**base,'time_ns':str(decision),'tick_start_ns':str(begin-100),
                       'map_publish_begin_ns':str(submit),'map_publish_end_ns':str(submit+1000),
                       'map_update_us':'1'}
                boundary = min(decision,begin)
                for observed in (boundary,boundary+1,0):
                    age = (decision-observed)/MS if 0<observed<=decision else float('nan')
                    row.update(observed_mono_ns=str(observed),observation_age_ms=str(age))
                    with self.subTest(health=health,decision=decision,observed=observed):
                        codes = [issue['code'] for issue in check_controls([row],'full')]
                        self.assertEqual(codes,[] if observed==boundary else ['invalid_trusted_observation'])
                row.update(observed_mono_ns=str(boundary),observation_age_ms=str((decision-boundary)/MS))
                for field in ('run_id','source_pid'):
                    with self.subTest(health=health,field=field):
                        issues = check_controls([row | {field:'0'}],'full')
                        self.assertEqual([issue['code'] for issue in issues],['invalid_trusted_observation'])

    def test_mixed_kernel_tuple_rejected(self):
        result=self.mutate('kernel.csv',lambda rows:rows[0].update(updated_mono_ns=str(int(rows[0]['updated_mono_ns'])+1)))
        self.assert_issue(result,'mixed_kernel_tuple')

    def test_map_write_must_be_bracketed_and_precede_consumption(self):
        p=control()
        begin=int(p['update_begin_ns'])
        p.update(tick_start_ns=p['time_ns'],map_publish_begin_ns=str(begin+400),
                 map_publish_end_ns=str(begin+900),map_update_us='.5')
        self.assertEqual(check_controls([p],'static',(600,1000,1400)),[])
        premature=dict(event(p),read_begin_ns=begin,read_ns=begin+100)
        issues=check_kernel([premature],[p],{410:0},1)
        self.assertIn('publication_read_order',[i['code'] for i in issues])
        for changed in ({'map_publish_end_ns':''},{'map_publish_end_ns':str(begin+3000)},
                        {'map_update_us':'.1'}):
            issues=check_controls([p | changed],'static',(600,1000,1400))
            self.assertIn('invalid_map_publication_interval',[i['code'] for i in issues])
        issues=check_controls([p | {'tick_start_ns':str(begin+1)}],'static',(600,1000,1400))
        self.assertIn('invalid_controller_tick_start',[i['code'] for i in issues])

    def test_each_stage_must_consume_a_healthy_controller_epoch(self):
        for missing in ((2,), (0, 1, 2)):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
                path = fixture(directory, 'static')
                controls = read_rows(path/'weights.csv')
                events = [event(controls[0] if stage in missing else publication, stage)
                          for publication in controls[1:3] for stage in range(3)]
                events.sort(key=lambda row: int(row['read_ns']))
                write_csv(path/'kernel.csv', events)
                result = analyze_run(path)
                self.assertFalse(result['full_integration_verified'])
                self.assertEqual(result['issues'], [
                    {'code':'valid_kernel_consumption_missing','missing_healthy_stages':list(missing)},
                ])

    def test_invalid_backend_and_map_timings_fail_integration(self):
        cases = (
            ('full', 'backend_update_us', 'NaN', 'backend_duration_mismatch'),
            ('full', 'backend_update_us', 'inf', 'backend_duration_mismatch'),
            ('full', 'map_update_us', 'NaN', 'invalid_map_update_duration'),
            ('full', 'map_update_us', '-123', 'invalid_map_update_duration'),
            ('full', 'map_update_us', '3', 'invalid_map_update_duration'),
            ('linux', 'map_update_us', '1', 'invalid_map_update_duration'),
            ('nice', 'map_update_us', '1', 'invalid_map_update_duration'),
        )
        for mode, field, value, issue in cases:
            with self.subTest(mode=mode, field=field, value=value):
                result = self.mutate('weights.csv', lambda rows: rows[1].update({field:value}), mode)
                self.assert_issue(result, issue)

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
        self.assert_issue(self.mutate('weights.csv',lambda rows:rows[1].update(actual_nice_a='0'),'nice'),'nice_readback_mismatch')

    def test_nice_request_must_match_weight_even_when_readback_agrees(self):
        result=self.mutate('weights.csv',lambda rows:rows[1].update(requested_nice_a='0',actual_nice_a='0'),'nice')
        self.assert_issue(result,'nice_request_weight_mismatch')
        self.assertFalse(result['full_integration_verified'])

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

    def test_nice_exit_can_be_confirmed_on_a_later_tick_without_extending_apply_time(self):
        publication,frames=nice_exit_fixture()
        frames[0][2][0]['count']=8
        active={stage:{**row,'count':9} for stage,row in frames[0][2].items()}
        frames.insert(1,(88,1110*MS,active))
        self.assertIsNone(corroborated_nice_exit(publication,0,frames,10,1,complete_run=True))
        proof=corroborated_nice_exit(publication,0,frames,10,1,complete_run=True,confirmation_ns=1120*MS)
        self.assertEqual(proof['confirmed_observation_ns'],1120*MS)
        self.assertEqual(proof['update_end_ns'],int(publication['update_end_ns']))
        self.assertIsNone(corroborated_nice_exit(publication,0,frames,10,1,complete_run=True,confirmation_ns=1110*MS))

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
        begin = int(publication['observed_mono_ns']) + 251 * MS
        publication.update(update_begin_ns=str(begin), update_end_ns=str(begin + 2000))
        self.assertIsNone(corroborated_nice_exit(publication, 0, frames, 10, 1, complete_run=True,
                                                  confirmation_ns=frames[1][1]))

    def test_nice_exit_is_narrowly_applied_by_complete_run_analysis(self):
        with tempfile.TemporaryDirectory() as directory:
            path=fixture(directory,'nice')
            rows=read_rows(path/'weights.csv')
            rows[2]['actual_nice_a']=''
            rows[-1]=fixture_control(4,'terminal','nice',2200*MS)
            rows[-1]['sample_age_a_ms']='100.5'
            rows[-1]['sample_age_c_ms']='101'
            write_csv(path/'weights.csv',rows)
            rows=read_rows(path/'requests.observations.csv')
            rows[6].update(count='1',compute_cpu_ns=str(MS))
            for row in rows[-3:]:
                row.update(time_ns=str(2200*MS),last_sample_ns=str(2200*MS))
            rows[-3]['last_sample_ns']=str(2100*MS+500000)
            rows[-1]['last_sample_ns']=str(2100*MS)
            write_csv(path/'requests.observations.csv',rows)
            result=analyze_run(path)
            self.assertTrue(result['passed'],result['issues'])
            self.assertEqual(len(result['nice_lifecycle_skips']),1)
            self.assertIsNone(result['nice_lifecycle_skips'][0]['actual_nice'])
            receipt=json.loads((path/'verification.json').read_text())
            receipt['commands'][0].remove('--require-controller')
            (path/'verification.json').write_text(json.dumps(receipt))
            self.assert_issue(analyze_run(path),'nice_identity_or_readback_missing')

    def test_nice_exit_receipt_links_a_later_observation(self):
        with tempfile.TemporaryDirectory() as directory:
            path = fixture(directory,'nice')
            controls = read_rows(path/'weights.csv')
            controls[2]['actual_nice_a'] = ''
            controls[-1] = fixture_control(4,'terminal','nice',2200*MS)
            controls[2]['sample_age_a_ms']='11'
            controls[-1]['sample_age_a_ms']='101.000001'
            controls[-1]['sample_age_c_ms']='101'
            write_csv(path/'weights.csv', controls)
            rows = read_rows(path/'requests.observations.csv')
            rows[6].update(count='1', compute_cpu_ns=str(MS), last_sample_ns=str(2090*MS))
            rows[9:9] = [{**row,'time_ns':str(2120*MS)} for row in rows[6:9]]
            for row in rows[-3:]:
                row.update(time_ns=str(2200*MS), last_sample_ns=str(2200*MS))
            # Computation ended before the observer acquired the lock, but the
            # worker had yet to acquire it to commit the final count.
            rows[-3]['last_sample_ns'] = str(2100*MS-1)
            rows[-1]['last_sample_ns'] = str(2100*MS)
            write_csv(path/'requests.observations.csv',rows)
            self.assert_issue(analyze_run(path),'nice_identity_or_readback_missing')

            log = path/'controller.log'
            with log.open('a') as stream:
                stream.write(f'[bpos-controller] nice_exit_confirmed epoch=3 stage=0 observed_mono_ns={2200*MS}\n')
            result = analyze_run(path)
            self.assertTrue(result['full_integration_verified'],result['issues'])
            self.assertEqual(len(result['nice_lifecycle_skips']),1)
            self.assertEqual(result['nice_lifecycle_skips'][0]['confirmed_observation_ns'],2200*MS)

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
