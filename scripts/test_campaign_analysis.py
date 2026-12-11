"""Paired analysis uses blocks, preserves failures, and verifies frozen inputs."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from analyze_campaign import (MODES, RUNNER_HELPERS, VALIDATOR_PATH, analyze_campaign, collect_run, digest,
                              paired_bootstrap, paired_comparisons)
from analyze_integration import analyze_run
from plan_repetitions import repetition_plan
from test_integration_analysis import fixture


def paired_fixture(blocks=3):
    specs=[]
    records={}
    values={'linux':120,'equal':110,'static':100,'cost':90,'frozen':85,'full':80,'nice':95}
    for block in range(blocks):
        for mode,mean in values.items():
            identifier=f'b{block}-{mode}'
            specs.append({'id':identifier,'block':block,'regime':'contended','mode':mode})
            records[identifier]={'id':identifier,'usable':True,'manifest_sha256':f'input-{block}',
                                 'primary':mean+block*3}
    return specs,records


class PairedAnalysisTests(unittest.TestCase):
    def test_paired_differences_cancel_shared_block_offsets(self):
        specs,records=paired_fixture()
        results=paired_comparisons(specs,records,resamples=500)
        h1=next(result for result in results if result['hypothesis']=='H1')
        self.assertEqual(h1['planned_blocks'],3)
        self.assertEqual(h1['estimate']['n_pairs'],3)
        self.assertEqual(h1['estimate']['mean_difference'],-10)
        self.assertEqual(h1['estimate']['ci95'],[-10,-10])
        self.assertEqual(len(h1['pairs']),3)
        self.assertEqual(len(results),5)

    def test_bootstrap_deterministic_whole_pair_resampling(self):
        first=paired_bootstrap([-10,0,40],seed=78,resamples=20000)
        second=paired_bootstrap([-10,0,40],seed=78,resamples=20000)
        self.assertEqual(first,second)
        self.assertEqual(first['mean_difference'],10)
        self.assertLessEqual(first['ci95'][0],0)
        self.assertGreaterEqual(first['ci95'][1],20)
        self.assertEqual(first['n_pairs'],3)

    def test_single_pair_has_no_uncertainty_interval(self):
        result=paired_bootstrap([7],resamples=100)
        self.assertEqual(result['mean_difference'],7)
        self.assertIsNone(result['ci95'])
        self.assertIn('One pair',result['limitation'])

    def test_failed_planned_pair_blocks_entire_comparison(self):
        specs,records=paired_fixture()
        records['b1-cost']['usable']=False
        results=paired_comparisons(specs,records,resamples=100)
        h1=next(result for result in results if result['hypothesis']=='H1')
        self.assertEqual(h1['status'],'blocked')
        self.assertIsNone(h1['estimate'])
        self.assertIsNone(h1['pairs'])
        self.assertEqual(h1['unavailable'][0]['run_id'],'b1-cost')
        h3=next(result for result in results if result['hypothesis']=='H3')
        self.assertEqual(h3['status'],'complete')

    def test_absent_or_duplicate_plan_condition_is_not_silently_ignored(self):
        specs,records=paired_fixture()
        missing=[spec for spec in specs if spec['id']!='b2-static']
        result=next(r for r in paired_comparisons(missing,records,resamples=100) if r['hypothesis']=='H1')
        self.assertEqual(result['status'],'blocked')
        duplicate=specs+[dict(specs[2],id='duplicate-static')]
        result=next(r for r in paired_comparisons(duplicate,records,resamples=100) if r['hypothesis']=='H1')
        self.assertEqual(result['status'],'blocked')

    def test_paired_manifests_must_match(self):
        specs,records=paired_fixture()
        records['b0-full']['manifest_sha256']='different-work'
        result=next(r for r in paired_comparisons(specs,records,resamples=100) if r['hypothesis']=='H3')
        self.assertEqual(result['status'],'blocked')
        self.assertEqual(result['unavailable'][0]['reason'],'paired_manifest_mismatch')

    def test_relative_effect_is_mean_of_paired_relative_effects(self):
        specs,records=paired_fixture(2)
        records['b0-static']['primary']=100
        records['b0-cost']['primary']=50
        records['b1-static']['primary']=1000
        records['b1-cost']['primary']=900
        result=next(r for r in paired_comparisons(specs,records,resamples=100) if r['hypothesis']=='H1')
        self.assertEqual(result['percent_estimate']['mean_difference'],-30)
        self.assertEqual(result['estimate']['mean_difference'],-75)

    def test_streams_stable_when_plan_order_changes(self):
        specs,records=paired_fixture()
        records['b0-cost']['primary']=101
        forward=paired_comparisons(specs,records,seed=123,resamples=100)
        reverse=paired_comparisons(list(reversed(specs)),records,seed=123,resamples=100)
        self.assertEqual(forward,reverse)

    def test_nonfinite_or_empty_differences_rejected(self):
        for values in ([],[float('nan')],[float('inf')]):
            with self.subTest(values=values), self.assertRaises(ValueError):
                paired_bootstrap(values)


class CampaignReceiptTests(unittest.TestCase):
    def checkpoint(self, root, run_id):
        run = root/'runs'/run_id
        return {'id':run_id, 'passed':True, 'receipt_sha256':digest(run/'verification.json'),
                'integration_sha256':digest(run/'integration.json')}

    def freeze(self,path,plan):
        path.write_text(json.dumps(plan))
        frozen=digest(path)
        (path.parent/'plan.sha256').write_text(f'{frozen}  plan.json\n')
        (path.parent/'campaign-status.json').write_text(json.dumps({
            'complete':True,'plan_sha256':frozen,
            'records':[self.checkpoint(path.parent, spec['id']) for spec in plan['runs']]}))

    def create_plan(self,directory,modes=('linux',),blocks=1,role='calibration'):
        directory=Path(directory)
        (directory/'runs').mkdir()
        (directory/'manifests').mkdir()
        specs=[]
        helpers={name:hashlib.sha256(('frozen/'+name).encode()).hexdigest() for name in RUNNER_HELPERS}
        for block in range(1,blocks+1):
            for mode in modes:
                identifier=f'b{block}-{mode}'
                run_path=directory/'runs'/identifier
                run_path.mkdir()
                fixture(run_path,mode)
                (run_path/'source-sha256.json').write_text(json.dumps(helpers))
                (run_path/'binary-sha256.json').write_text('{}')
                analysis=analyze_run(run_path)
                self.assertTrue(analysis['passed'], analysis['issues'])
                (run_path/'integration.json').write_text(json.dumps(analysis))
                receipt=json.loads((run_path/'verification.json').read_text())
                manifest=directory/'manifests'/'fixed.csv'
                manifest.write_bytes((run_path/'manifest.csv').read_bytes())
                specs.append({'id':identifier,'block':block,'regime':'test','mode':mode,
                              'manifest':'manifests/fixed.csv','manifest_sha256':receipt['manifest_sha256'],
                              'static':'600,1000,1400','frozen':'1,1,1.5','diagnostics':mode not in ('linux','nice')})
        plan={'schema':'bpos-campaign-v1','role':role,'frozen_before_execution':True,
              'created_utc':'2026-11-30T00:00:00Z','runner_source_sha256':helpers,
              'configuration':{'capacity':8,'worker_cpu':1,'blocks':blocks,'rates':{'test':1},
                               'phase_seconds':1,'phases':2,'ops_per_ms':1,'jitter_fraction':0,'window_ns':1_500_000_000},
              'calibration_constants':{'calibration_verified':True,'static':'600,1000,1400','frozen':'1,1,1.5'},
              'runs':specs}
        path=directory/'plan.json'
        self.freeze(path,plan)
        return path,plan

    def amend_plan(self,path,plan,reused_count=4):
        original=path.read_bytes()
        original_hash=hashlib.sha256(original).hexdigest()
        (path.parent/'original-plan.json').write_bytes(original)
        (path.parent/'original-plan.sha256').write_text(f'{original_hash}  original-plan.json\n')
        old=plan['runner_source_sha256'][VALIDATOR_PATH]
        new=hashlib.sha256(b'amended validator').hexdigest()
        plan['runner_source_sha256'][VALIDATOR_PATH]=new
        reused=[]
        for index,spec in enumerate(plan['runs']):
            run=path.parent/'runs'/spec['id']
            if index>=reused_count:
                archived=json.loads((run/'source-sha256.json').read_text())
                archived[VALIDATOR_PATH]=new
                (run/'source-sha256.json').write_text(json.dumps(archived))
                continue
            (run/'integration-original.json').write_text('{"passed": false, "analysis_revision": "old-test"}')
            reused.append({'id':spec['id'],'original_run_path':str(path.parent/'original-runs'/spec['id']),
                           'original_integration_sha256':digest(run/'integration-original.json'),
                           'fresh_integration_sha256':digest(run/'integration.json'),
                           'raw_file_sha256':{p.name:digest(p) for p in run.iterdir()
                                              if p.name not in ('integration.json','integration-original.json')}})
        plan['analysis_amendment']={'original_plan_sha256':original_hash,
            'original_plan_created_utc':plan['created_utc'],'amended_utc':'2026-11-30T01:00:00Z',
            'reason':'Synthetic lifecycle-validator amendment; workload design unchanged.',
            'validator':{'path':VALIDATOR_PATH,'old_sha256':old,'new_sha256':new},
            'reused_runs':reused,'first_new_run_index':reused_count+1}
        self.freeze(path,plan)

    def test_frozen_design_must_describe_actual_replay(self):
        with tempfile.TemporaryDirectory() as directory:
            path, plan = self.create_plan(directory, MODES, blocks=2, role='evaluation')
            for changed in ({'phases':6}, {'rates':{'test':4}}, {'phase_seconds':2},
                            {'ops_per_ms':2}, {'window_ns':123}):
                with self.subTest(changed=changed):
                    self.freeze(path, plan | {'configuration': plan['configuration'] | changed})
                    result = analyze_campaign(path, resamples=10)
                    self.assertFalse(result['complete'])
                    self.assertEqual(result['usable_runs'],0)
                    self.assertTrue(all(c['estimate'] is None for c in result['comparisons']))

    def test_synthetic_campaign_collects_independent_raw_analysis(self):
        with tempfile.TemporaryDirectory() as directory:
            path,_=self.create_plan(directory)
            result=analyze_campaign(path,resamples=100)
            self.assertTrue(result['complete'],result['failures'])
            self.assertEqual(result['planned_runs'],1)
            self.assertEqual(result['runs'][0]['transition_count'],1)
            self.assertEqual(result['run_metrics'][0]['primary_area_request_ms'],500)
            self.assertTrue(result['runs'][0]['integration']['full_integration_verified'])

    def test_missing_run_retained_and_group_estimate_suppressed(self):
        with tempfile.TemporaryDirectory() as directory:
            path,plan=self.create_plan(directory)
            plan['runs'].append(dict(plan['runs'][0],id='missing',block=1))
            path.write_text(json.dumps(plan))
            result=analyze_campaign(path,resamples=100)
            self.assertFalse(result['complete'])
            self.assertEqual(result['planned_runs'],2)
            self.assertEqual(result['usable_runs'],1)
            self.assertEqual(result['failures'][0]['id'],'missing')
            self.assertIsNone(result['groups'][0]['metrics'])

    def test_plan_manifest_and_control_changes_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path,plan=self.create_plan(directory,('static',))
            spec=copy.deepcopy(plan['runs'][0]);spec['static']='1000,1000,1000'
            checkpoint=self.checkpoint(path.parent,spec['id'])
            result=collect_run(spec,path.parent,plan,checkpoint)
            self.assertFalse(result['usable'])
            self.assertIn('control_configuration_differs_from_plan',[issue['code'] for issue in result['issues']])
            (Path(directory)/spec['manifest']).write_text('changed')
            result=collect_run(plan['runs'][0],path.parent,plan,checkpoint)
            self.assertIn('planned_manifest_changed_or_missing',[issue['code'] for issue in result['issues']])

    def test_frozen_binary_manifest_mismatch_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path,plan=self.create_plan(directory)
            plan['binary_sha256']={'target/bin':'abc'}
            run=Path(directory)/'runs'/plan['runs'][0]['id']
            (run/'binary-sha256.json').write_text(json.dumps({'target/bin':'def'}))
            spec=plan['runs'][0]
            result=collect_run(spec,path.parent,plan,self.checkpoint(path.parent,spec['id']))
            self.assertFalse(result['usable'])
            self.assertIn('binary_differs_from_frozen_plan',[issue['code'] for issue in result['issues']])

    def test_evaluation_requires_promised_comparisons(self):
        with tempfile.TemporaryDirectory() as directory:
            path,plan=self.create_plan(directory)
            plan['role']='evaluation'
            path.write_text(json.dumps(plan))
            result=analyze_campaign(path,resamples=100)
            self.assertFalse(result['complete'])
            self.assertEqual(len(result['comparisons']),5)
            self.assertTrue(all(r['estimate'] is None for r in result['comparisons']))

    def test_frozen_evaluation_requires_exact_declared_design(self):
        with tempfile.TemporaryDirectory() as directory:
            path,_=self.create_plan(directory,MODES,blocks=2,role='evaluation')
            result=analyze_campaign(path,resamples=100)
            self.assertTrue(result['complete'],(result['issues'],result['failures']))
            self.assertTrue(all(r['estimate']['n_pairs']==2 for r in result['comparisons']))

    def test_checkpoint_rejects_a_changed_but_valid_completion_journal(self):
        with tempfile.TemporaryDirectory() as directory:
            plan,_=self.create_plan(directory,MODES,role='evaluation')
            run=plan.parent/'runs'/'b1-cost'
            journal=run/'requests.completions.csv'
            journal.write_bytes(journal.read_bytes().replace(b'2500000000', b'2550000000'))
            self.assertTrue(analyze_run(run)['passed'])
            result=analyze_campaign(plan,resamples=10)
            self.assertFalse(result['complete'])
            self.assertEqual(result['failures'],[{'id':'b1-cost','issues':[
                {'code':'checkpoint_input_hash_mismatch','files':[journal.name]}]}])
            self.assertIsNone(next(c for c in result['comparisons'] if c['hypothesis']=='H1')['estimate'])

    def test_checkpoint_requires_matching_saved_receipts(self):
        for name in ('integration.json','verification.json'):
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                plan,_=self.create_plan(directory)
                changed=plan.parent/'runs'/'b1-linux'/name
                changed.write_bytes(changed.read_bytes()+b'\n')
                result=analyze_campaign(plan,resamples=10)
                self.assertFalse(result['complete'])
                self.assertEqual(result['failures'][0]['issues'],
                                 [{'code':'checkpoint_receipt_hash_mismatch','file':name}])

    def test_repetition_plan_uses_verified_raw_metrics(self):
        with tempfile.TemporaryDirectory() as directory:
            plan, _ = self.create_plan(directory, ('cost', 'full'), blocks=2, role='pilot')
            runs = plan.parent/'runs'
            for run in runs.iterdir():
                saved = json.loads((run/'integration.json').read_text())['completion']
                (run/'analysis.json').write_text(json.dumps(saved))
            expected = repetition_plan(plan)
            self.assertEqual(expected['blocks_per_regime'], 10)
            self.assertIn('runs/b1-full/integration.json', expected['input_sha256'])

            derived = runs/'b1-full'/'analysis.json'
            changed = json.loads(derived.read_text())
            changed['primary']['mean_transition_area_request_ms'] = 1_000_000
            derived.write_text(json.dumps(changed))
            self.assertEqual(repetition_plan(plan), expected)

            journal = runs/'b1-full'/'requests.completions.csv'
            journal.write_bytes(journal.read_bytes().replace(b'2500000000', b'2550000000'))
            with self.assertRaisesRegex(ValueError, 'checkpoint_input_hash_mismatch'):
                repetition_plan(plan)

    def test_complete_status_requires_an_unambiguous_checkpoint_per_run(self):
        for change in ('missing','duplicate','no_hashes'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as directory:
                plan,_=self.create_plan(directory)
                path=plan.parent/'campaign-status.json'
                status=json.loads(path.read_text())
                records=status['records']
                if change=='missing':
                    records.clear()
                elif change=='duplicate':
                    records.append(records[0])
                else:
                    del records[0]['receipt_sha256']
                path.write_text(json.dumps(status))
                result=analyze_campaign(plan,resamples=10)
                self.assertFalse(result['complete'])
                self.assertEqual(result['usable_runs'],0)

    def test_checkpoint_order_and_failure_markers_block_evaluation(self):
        with tempfile.TemporaryDirectory() as directory:
            plan, _ = self.create_plan(directory, MODES, role='evaluation')
            status = plan.parent/'campaign-status.json'
            complete = json.loads(status.read_text())
            changes = (
                ({'records':list(reversed(complete['records']))}, 'campaign_status_records_invalid'),
                ({'failed_run':'b1-full'}, 'campaign_run_failed'),
            )
            for change, issue in changes:
                with self.subTest(issue=issue):
                    status.write_text(json.dumps(complete | change))
                    result = analyze_campaign(plan, resamples=10)
                    self.assertFalse(result['complete'])
                    self.assertIn(issue, [row['code'] for row in result['issues']])
                    self.assertTrue(all(row['status'] == 'blocked' for row in result['comparisons']))

    def test_duplicate_launch_prevents_using_pilot_for_repetition_planning(self):
        with tempfile.TemporaryDirectory() as directory:
            path, plan = self.create_plan(directory, ('cost', 'full'), blocks=2, role='pilot')
            records = [json.dumps({'id':spec['id']}) for spec in plan['runs']]
            records.insert(1, records[0])
            (path.parent/'execution.jsonl').write_text('\n'.join(records)+'\n')
            with self.assertRaisesRegex(ValueError, 'campaign_launch_journal_invalid'):
                repetition_plan(path)

    def test_editing_plan_after_execution_blocks_all_effects(self):
        with tempfile.TemporaryDirectory() as directory:
            path,plan=self.create_plan(directory,MODES,blocks=2,role='evaluation')
            plan['runs']=[spec for spec in plan['runs'] if spec['block']==1]
            path.write_text(json.dumps(plan))
            result=analyze_campaign(path,resamples=100)
            codes={issue['code'] for issue in result['issues']}
            self.assertTrue({'frozen_plan_hash_mismatch','campaign_plan_hash_mismatch',
                             'evaluation_plan_cardinality'}<=codes)
            self.assertFalse(result['complete'])
            self.assertTrue(all(r['status']=='blocked' and r['estimate'] is None and r['pairs'] is None
                                for r in result['comparisons']))

    def test_omitted_whole_block_is_invalid_even_with_matching_local_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            path,plan=self.create_plan(directory,MODES,blocks=2,role='evaluation')
            plan['runs']=[spec for spec in plan['runs'] if spec['block']==1]
            self.freeze(path,plan)
            result=analyze_campaign(path,resamples=100)
            issue=next(i for i in result['issues'] if i['code']=='evaluation_plan_cardinality')
            self.assertEqual(issue['expected_runs'],14)
            self.assertEqual(len(issue['missing']),7)
            self.assertTrue(all(r['estimate'] is None for r in result['comparisons']))

    def test_original_campaign_hash_is_required_even_if_sibling_hash_matches(self):
        with tempfile.TemporaryDirectory() as directory:
            path,_=self.create_plan(directory,MODES,role='evaluation')
            (path.parent/'campaign-status.json').write_text(json.dumps({
                'complete':True,'plan_sha256':'0'*64}))
            result=analyze_campaign(path,resamples=100)
            self.assertIn('campaign_plan_hash_mismatch',[i['code'] for i in result['issues']])
            self.assertTrue(all(r['estimate'] is None for r in result['comparisons']))

    def test_missing_digest_or_execution_receipt_cannot_prove_freeze(self):
        for filename,code in [('plan.sha256','frozen_plan_hash_missing'),
                              ('campaign-status.json','campaign_status_missing_or_invalid')]:
            with self.subTest(filename=filename),tempfile.TemporaryDirectory() as directory:
                path,_=self.create_plan(directory,MODES,role='evaluation')
                (path.parent/filename).unlink()
                result=analyze_campaign(path,resamples=100)
                self.assertIn(code,[i['code'] for i in result['issues']])
                self.assertTrue(all(r['estimate'] is None for r in result['comparisons']))

    def test_all_spec_controls_must_match_embedded_frozen_calibration(self):
        with tempfile.TemporaryDirectory() as directory:
            path,plan=self.create_plan(directory,MODES,role='evaluation')
            plan['runs'][0]['frozen']='1,1,2'
            self.freeze(path,plan)
            result=analyze_campaign(path,resamples=100)
            self.assertIn('evaluation_control_differs_from_frozen_calibration',
                          [i['code'] for i in result['issues']])
            self.assertTrue(all(r['estimate'] is None for r in result['comparisons']))

    def test_incomplete_execution_and_unverified_calibration_block_effects(self):
        with tempfile.TemporaryDirectory() as directory:
            path,plan=self.create_plan(directory,MODES,role='evaluation')
            plan['calibration_constants']['calibration_verified']=False
            self.freeze(path,plan)
            status=json.loads((path.parent/'campaign-status.json').read_text())
            status['complete']=False
            (path.parent/'campaign-status.json').write_text(json.dumps(status))
            result=analyze_campaign(path,resamples=100)
            self.assertTrue({'campaign_execution_incomplete','frozen_calibration_constants_missing_or_invalid'}
                            <={i['code'] for i in result['issues']})
            self.assertTrue(all(r['estimate'] is None for r in result['comparisons']))

    def test_unamended_runs_require_exact_archived_helper_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            path,plan=self.create_plan(directory,MODES,role='evaluation')
            run=path.parent/'runs'/'b1-cost'
            archived=json.loads((run/'source-sha256.json').read_text())
            archived['scripts/run_pipeline.py']='0'*64
            (run/'source-sha256.json').write_text(json.dumps(archived))
            result=analyze_campaign(path,resamples=100)
            failed=next(r for r in result['runs'] if r['id']=='b1-cost')
            self.assertIn('archived_runner_helper_mismatch',[i['code'] for i in failed['issues']])
            h1=next(c for c in result['comparisons'] if c['hypothesis']=='H1')
            h3=next(c for c in result['comparisons'] if c['hypothesis']=='H3')
            self.assertIsNone(h1['estimate'])
            self.assertIsNotNone(h3['estimate'])

    def test_amended_prefix_accepts_only_recorded_old_validator(self):
        with tempfile.TemporaryDirectory() as directory:
            path,plan=self.create_plan(directory,MODES,role='evaluation')
            self.amend_plan(path,plan)
            result=analyze_campaign(path,resamples=100)
            self.assertTrue(result['complete'],(result['issues'],result['failures']))
            self.assertEqual(sum(r['provenance']['reused'] for r in result['runs']),4)
            self.assertTrue(all('nice_lifecycle_skips' in r['integration'] for r in result['runs']))
            self.assertEqual(result['analysis_amendment']['first_new_run_index'],5)

    def test_old_validator_is_not_allowed_on_new_runs(self):
        with tempfile.TemporaryDirectory() as directory:
            path,plan=self.create_plan(directory,MODES,role='evaluation')
            self.amend_plan(path,plan)
            run=path.parent/'runs'/'b1-frozen'
            archived=json.loads((run/'source-sha256.json').read_text())
            archived[VALIDATOR_PATH]=plan['analysis_amendment']['validator']['old_sha256']
            (run/'source-sha256.json').write_text(json.dumps(archived))
            result=analyze_campaign(path,resamples=100)
            failed=next(r for r in result['runs'] if r['id']=='b1-frozen')
            self.assertIn('archived_runner_helper_mismatch',[i['code'] for i in failed['issues']])
            self.assertIsNone(next(c for c in result['comparisons'] if c['hypothesis']=='H2_frozen')['estimate'])
            self.assertIsNotNone(next(c for c in result['comparisons'] if c['hypothesis']=='H1')['estimate'])

    def test_reused_raw_and_both_integration_receipts_are_hash_checked(self):
        for filename,code in [('benchmark.log','reused_raw_file_hash_mismatch'),
                              ('integration-original.json','reused_integration_hash_mismatch'),
                              ('integration.json','reused_integration_hash_mismatch')]:
            with self.subTest(filename=filename),tempfile.TemporaryDirectory() as directory:
                path,plan=self.create_plan(directory,MODES,role='evaluation')
                self.amend_plan(path,plan)
                altered=path.parent/'runs'/'b1-cost'/filename
                altered.write_bytes(altered.read_bytes()+b'\n')
                if filename=='integration.json':
                    # A matching status hash cannot override the amendment's separate frozen hash.
                    self.freeze(path,plan)
                result=analyze_campaign(path,resamples=100)
                failed=next(r for r in result['runs'] if r['id']=='b1-cost')
                self.assertIn(code,[i['code'] for i in failed['issues']])
                self.assertIsNone(next(c for c in result['comparisons'] if c['hypothesis']=='H1')['estimate'])

    def test_reused_proof_cannot_omit_an_analyzer_input(self):
        with tempfile.TemporaryDirectory() as directory:
            path,plan=self.create_plan(directory,MODES,role='evaluation')
            self.amend_plan(path,plan)
            entry=next(e for e in plan['analysis_amendment']['reused_runs'] if e['id']=='b1-cost')
            del entry['raw_file_sha256']['weights.csv']
            self.freeze(path,plan)
            result=analyze_campaign(path,resamples=100)
            failed=next(r for r in result['runs'] if r['id']=='b1-cost')
            self.assertIn('reused_raw_proof_incomplete',[i['code'] for i in failed['issues']])

    def test_amendment_reuse_must_be_original_order_prefix(self):
        for corruption in ('order','next_index'):
            with self.subTest(corruption=corruption),tempfile.TemporaryDirectory() as directory:
                path,plan=self.create_plan(directory,MODES,role='evaluation')
                self.amend_plan(path,plan)
                amendment=plan['analysis_amendment']
                if corruption=='order':amendment['reused_runs'].reverse()
                else:amendment['first_new_run_index']=6
                self.freeze(path,plan)
                result=analyze_campaign(path,resamples=100)
                self.assertIn('analysis_amendment_not_original_order_prefix',[i['code'] for i in result['issues']])
                self.assertTrue(all(c['estimate'] is None for c in result['comparisons']))

    def test_amendment_cannot_change_runtime_helper_or_workload_design(self):
        for corruption,code in [('helper','analysis_amendment_changed_runtime_helpers'),
                                ('design','analysis_amendment_changed_frozen_design')]:
            with self.subTest(corruption=corruption),tempfile.TemporaryDirectory() as directory:
                path,plan=self.create_plan(directory,MODES,role='evaluation')
                self.amend_plan(path,plan)
                if corruption=='helper':plan['runner_source_sha256']['scripts/run_pipeline.py']='0'*64
                else:plan['configuration']['capacity']=9
                self.freeze(path,plan)
                result=analyze_campaign(path,resamples=100)
                self.assertIn(code,[i['code'] for i in result['issues']])
                self.assertTrue(all(c['estimate'] is None for c in result['comparisons']))

    def test_preserved_original_plan_hash_and_timestamp_must_match(self):
        for corruption,code in [('bytes','analysis_amendment_original_plan_hash_mismatch'),
                                ('created','analysis_amendment_original_creation_mismatch')]:
            with self.subTest(corruption=corruption),tempfile.TemporaryDirectory() as directory:
                path,plan=self.create_plan(directory,MODES,role='evaluation')
                self.amend_plan(path,plan)
                if corruption=='bytes':
                    original=path.parent/'original-plan.json'
                    original.write_bytes(original.read_bytes()+b'\n')
                else:
                    plan['analysis_amendment']['original_plan_created_utc']='wrong timestamp'
                    self.freeze(path,plan)
                result=analyze_campaign(path,resamples=100)
                self.assertIn(code,[i['code'] for i in result['issues']])
                self.assertTrue(all(c['estimate'] is None for c in result['comparisons']))


if __name__=='__main__':
    unittest.main()
