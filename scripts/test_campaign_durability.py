"""Offline durability/failure-order checks; subprocesses are always mocked."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import run_campaign as driver


class CampaignDurabilityTests(unittest.TestCase):
    def setUp(self):
        self.temporary=tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.base=Path(self.temporary.name)
        self.checkout=self.base/'checkout';self.checkout.mkdir()
        self.campaign=self.base/'campaign';self.campaign.mkdir()
        self.binaries={}
        for name in driver.BINARY_PATHS:
            path=self.checkout/name;path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(name.encode())
            self.binaries[name]=driver.digest(path)
        helper=self.checkout/'scripts/run_campaign.py'
        helper.parent.mkdir(parents=True,exist_ok=True);helper.write_text('frozen helper fixture')
        (self.campaign/'manifests').mkdir()
        manifest=self.campaign/'manifests/work.csv';manifest.write_text('fixed work fixture\n')
        (self.campaign/'original-plan.json').write_text('{"provenance":"prior plan"}\n')
        self.config={'capacity':8,'worker_cpu':1,'control_cpu':0,'timeout':90}
        self.specs=[{'id':f'run-{i}','manifest':'manifests/work.csv',
            'manifest_sha256':driver.digest(manifest),'mode':'linux','static':'600,900,1500',
            'frozen':'1,1,1.25','diagnostics':False} for i in (1,2)]
        self.sources={'scripts/run_campaign.py':driver.digest(helper)}
        plan={'frozen_before_execution':True,'binary_sha256':self.binaries,
            'runner_source_sha256':self.sources,
            'configuration':self.config,'runs':self.specs}
        self.plan=self.campaign/'plan.json';self.plan.write_text(json.dumps(plan))
        (self.campaign/'plan.sha256').write_text(driver.digest(self.plan)+'  plan.json\n')
        self.events=[]

    def create_attempt(self,spec,passed=True,integration=False):
        out=self.campaign/'runs'/spec['id'];out.mkdir(parents=True)
        config={**self.config,**{key:spec[key] for key in ('mode','static','frozen','diagnostics')}}
        (out/'verification.json').write_text(json.dumps({'passed':passed,
            'manifest_sha256':spec['manifest_sha256'],'configuration':config}))
        (out/'binary-sha256.json').write_text(json.dumps(self.binaries))
        (out/'source-sha256.json').write_text(json.dumps(self.sources))
        (out/'raw.csv').write_text('id,value\n1,evidence\n')
        (out/'source.tar.gz').write_bytes(b'opaque archive fixture')
        (out/'nested').mkdir();(out/'nested/extra.log').write_text('nested evidence\n')
        if integration:
            inputs={str(p.relative_to(out)):driver.digest(p) for p in out.rglob('*') if p.is_file()}
            (out/'integration.json').write_text(json.dumps({'passed':True,'input_sha256':inputs}))
        return out

    def mocks(self,passed=True,raw_failure=False,status_directory_failure=False):
        stack=ExitStack();self.addCleanup(stack.close)
        real_fsync=os.fsync;real_replace=os.replace
        def fsync(fd):
            path=Path(os.readlink(f'/proc/self/fd/{fd}'))
            self.events.append(('fsync',path))
            if raw_failure and path.name=='raw.csv':raise OSError('injected evidence flush failure')
            if (status_directory_failure and path==self.campaign and
                    (self.campaign/'campaign-status.json').exists()):
                raise OSError('injected status directory flush failure')
            return real_fsync(fd)
        def replace(source,destination):
            self.events.append(('replace',Path(destination)))
            return real_replace(source,destination)
        def launch(command,**kwargs):
            out=Path(command[command.index('--output')+1])
            self.events.append(('launch',out))
            self.create_attempt(next(s for s in self.specs if s['id']==out.name),passed)
            class Child:
                def wait(self,timeout):return 0 if passed else 1
            return Child()
        stack.enter_context(patch.object(driver,'ROOT',self.checkout))
        stack.enter_context(patch.object(driver.os,'sched_setaffinity'))
        stack.enter_context(patch.object(driver.os,'fsync',side_effect=fsync))
        stack.enter_context(patch.object(driver.os,'replace',side_effect=replace))
        stack.enter_context(patch.object(driver,'analyze_run',return_value={'passed':passed}))
        return stack.enter_context(patch.object(driver.subprocess,'Popen',side_effect=launch))

    def test_plan_and_all_raw_files_are_durable_before_status_and_next_launch(self):
        child=self.mocks()
        self.assertTrue(driver.run(self.plan))
        self.assertEqual(child.call_count,2)
        launches=[i for i,e in enumerate(self.events) if e[0]=='launch']
        status=self.campaign/'campaign-status.json'
        publications=[i for i,e in enumerate(self.events) if e==('replace',status)]
        for name in ('plan.json','plan.sha256','original-plan.json','manifests/work.csv',
                     'manifests','.'):
            path=self.campaign/name
            self.assertIn(('fsync',path),self.events[:launches[0]])
        self.assertIn(('fsync',self.base),self.events[:launches[0]])
        for index,spec in enumerate(self.specs):
            out=self.campaign/'runs'/spec['id'];publication=publications[index]
            between=self.events[launches[index]:publication]
            for name in ('raw.csv','verification.json','integration.json','binary-sha256.json','source-sha256.json',
                         'source.tar.gz','nested/extra.log','nested','.'):
                self.assertIn(('fsync',out/name),between)
            raw=max(i for i,e in enumerate(self.events[:publication]) if e==('fsync',out/'raw.csv'))
            directory=max(i for i,e in enumerate(self.events[:publication]) if e==('fsync',out))
            parent=max(i for i,e in enumerate(self.events[:publication]) if e==('fsync',out.parent))
            self.assertLess(raw,directory);self.assertLess(directory,parent)
            self.assertIn(('fsync',self.campaign/'execution.jsonl'),between)
            end=launches[index+1] if index+1<len(launches) else len(self.events)
            self.assertIn(('fsync',self.campaign),self.events[publication+1:end])
        result=json.loads(status.read_text())
        self.assertTrue(result['complete']);self.assertIn('between-run',result['durability'])
        self.assertTrue(all(r['evidence_checkpoint_ns']>0 for r in result['records']))

    def test_evidence_flush_failure_stops_before_status_or_second_workload(self):
        child=self.mocks(raw_failure=True)
        with self.assertRaisesRegex(OSError,'evidence flush'):driver.run(self.plan)
        self.assertEqual(child.call_count,1)
        self.assertFalse((self.campaign/'campaign-status.json').exists())
        self.assertEqual((self.campaign/'runs/run-1/raw.csv').read_text(),'id,value\n1,evidence\n')
        self.assertFalse((self.campaign/'runs/run-2').exists())

    def test_status_directory_flush_failure_also_prevents_next_workload(self):
        child=self.mocks(status_directory_failure=True)
        with self.assertRaisesRegex(OSError,'status directory flush'):driver.run(self.plan)
        self.assertEqual(child.call_count,1)
        # Replacement was visible, but fsync failed: do not claim durable success
        # by starting another workload. A subsequent resume must checkpoint again.
        self.assertEqual(len(json.loads((self.campaign/'campaign-status.json').read_text())['records']),1)

    def test_successful_resume_checkpoints_existing_raw_evidence_without_launch(self):
        out=self.create_attempt(self.specs[0],integration=True)
        before={p.relative_to(out):hashlib.sha256(p.read_bytes()).hexdigest()
                for p in out.rglob('*') if p.is_file()}
        child=self.mocks()
        self.assertFalse(driver.run(self.plan,limit=0))
        child.assert_not_called()
        publication=self.events.index(('replace',self.campaign/'campaign-status.json'))
        self.assertIn(('fsync',out/'raw.csv'),self.events[:publication])
        self.assertIn(('fsync',out),self.events[:publication])
        self.assertEqual(before,{p.relative_to(out):hashlib.sha256(p.read_bytes()).hexdigest()
                                 for p in out.rglob('*') if p.is_file()})

    def test_failed_workload_evidence_is_flushed_and_preserved_without_next_launch(self):
        child=self.mocks(passed=False)
        with self.assertRaisesRegex(RuntimeError,'run failed'):driver.run(self.plan)
        self.assertEqual(child.call_count,1)
        status=self.campaign/'campaign-status.json'
        publication=self.events.index(('replace',status))
        self.assertIn(('fsync',self.campaign/'runs/run-1/raw.csv'),self.events[:publication])
        self.assertEqual(json.loads(status.read_text())['failed_run'],'run-1')
        self.assertFalse(json.loads(status.read_text())['complete'])

    def test_resume_rejects_passed_receipt_with_lost_raw_bytes_after_crash(self):
        out=self.create_attempt(self.specs[0],integration=True)
        (out/'raw.csv').write_bytes(b'')
        child=self.mocks()
        with self.assertRaisesRegex(ValueError,'existing raw evidence changed'):
            driver.run(self.plan)
        child.assert_not_called()
        self.assertFalse((self.campaign/'campaign-status.json').exists())
        self.assertEqual((out/'raw.csv').read_bytes(),b'')

    def test_resume_without_raw_hashes_cannot_claim_a_durable_success(self):
        out=self.create_attempt(self.specs[0],integration=True)
        (out/'integration.json').write_text('{"passed":true}')
        child=self.mocks()
        with self.assertRaisesRegex(ValueError,'lacks raw input hashes'):
            driver.run(self.plan)
        child.assert_not_called()

    def test_resume_requires_archived_helper_hashes_to_match_frozen_plan(self):
        out=self.create_attempt(self.specs[0],integration=True)
        (out/'source-sha256.json').write_text(json.dumps({'scripts/run_campaign.py':'different source'}))
        child=self.mocks()
        with self.assertRaisesRegex(ValueError,'different runner sources'):
            driver.run(self.plan)
        child.assert_not_called()
        self.assertFalse((self.campaign/'campaign-status.json').exists())

    def test_resume_rejects_lost_source_manifest(self):
        out=self.create_attempt(self.specs[0],integration=True)
        (out/'source-sha256.json').write_bytes(b'')
        child=self.mocks()
        with self.assertRaises(json.JSONDecodeError):driver.run(self.plan)
        child.assert_not_called()
        self.assertFalse((self.campaign/'campaign-status.json').exists())

    def test_atomic_save_preserves_old_status_on_pre_replace_failures(self):
        path=self.campaign/'campaign-status.json';old=b'{"complete":false,"old":true}\n'
        for failure in ('fsync','replace'):
            with self.subTest(failure=failure):
                path.write_bytes(old)
                with patch.object(driver.os,failure,side_effect=OSError('injected pre-replace failure')):
                    with self.assertRaisesRegex(OSError,'pre-replace'):
                        driver.save(path,{'complete':True})
                self.assertEqual(path.read_bytes(),old)
                self.assertEqual(list(self.campaign.glob('.campaign-status.json.*.tmp')),[])

    def test_atomic_save_shortens_json_without_trailing_bytes(self):
        path=self.campaign/'campaign-status.json'
        path.write_text(json.dumps({'long':'x'*10000}))
        driver.save(path,{'complete':True})
        self.assertEqual(path.read_bytes(),b'{\n  "complete": true\n}\n')

    def test_symlink_evidence_and_json_targets_are_rejected(self):
        outside=self.base/'outside';outside.write_text('preserve external bytes')
        (self.campaign/'link').symlink_to(outside)
        with self.assertRaisesRegex(ValueError,'symlink evidence'):driver.sync_tree(self.campaign)
        with self.assertRaisesRegex(ValueError,'non-regular JSON'):
            driver.save(self.campaign/'link',{'replace':True})
        self.assertEqual(outside.read_text(),'preserve external bytes')
        (self.base/'linked-directory').symlink_to(self.campaign,target_is_directory=True)
        with self.assertRaises(OSError):driver.sync_tree(self.base/'linked-directory')

    def test_plan_symlink_fails_before_any_workload(self):
        (self.campaign/'manifests/link').symlink_to(self.base)
        child=self.mocks()
        with self.assertRaisesRegex(ValueError,'symlink evidence'):driver.run(self.plan)
        child.assert_not_called()


if __name__=='__main__':unittest.main()
