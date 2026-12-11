"""Guard the independent analysis against corrupted or incomplete evidence.

The saved run is a fixture, not a fresh privileged experiment. Mutate one item
at a time in a temporary copy; never modify archived evidence.
"""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

from analyze_weight_step import analyze_trial, interpolate
from weight_step import validation_lock

FIXTURE = Path(__file__).parent/'fixtures/weight-step-trial-01.tar.gz'
INPUTS = ('publications.csv','kernel.csv','cpu_samples.csv','phases.csv',
          'workers.csv','loader.log','state.jsonl')


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.trial = self.root/'trial-01'
        self.trial.mkdir()
        with tarfile.open(FIXTURE, 'r:gz') as archive:
            for name in INPUTS:
                with archive.extractfile(name) as stream:
                    (self.trial/name).write_bytes(stream.read())

    def test_cpu_clock_interpolation_and_missing_coverage(self):
        points = [(10,0),(20,4),(30,4),(40,8)]
        self.assertEqual(interpolate(points,25),4)
        self.assertEqual(interpolate(points,35),6)
        self.assertEqual(interpolate(points,40),8)
        for t in (9,41):
            with self.assertRaises(ValueError):
                interpolate(points,t)

    def edit_rows(self, file, change):
        path = self.trial/file
        with path.open() as f:
            reader = csv.DictReader(f)
            fields, rows = reader.fieldnames, list(reader)
        change(rows)
        with path.open('w') as f:
            writer = csv.DictWriter(f,fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)

    def mutate(self, file, change):
        self.edit_rows(file, change)
        return analyze_trial(self.trial,'steps',1)

    def test_saved_trace_passes(self):
        result = analyze_trial(self.trial,'steps',1)
        self.assertTrue(result['passed'],json.dumps(result['violations']))

    def test_summed_cpu_counters_must_fit_one_cpu(self):
        def double(rows):
            for row in rows:
                row['cpu_ns'] = str(2 * int(row['cpu_ns']))
        result = self.mutate('cpu_samples.csv', double)
        self.assertFalse(result['passed'])
        self.assertEqual(result['violations']['single_cpu_capacity_exceeded'], 4)
        self.assertNotIn('share_tolerance', result['violations'])

    def test_settled_cpu_requires_each_worker_and_close_endpoint_samples(self):
        with (self.trial/'phases.csv').open() as stream:
            phase = next(r for r in csv.DictReader(stream) if r['phase']=='favor_a')
        start = int(phase['start_ns'])
        samples = (self.trial/'cpu_samples.csv').read_bytes()
        for case, target, violation in [('whole_phase',None,'insufficient_stage_cpu_samples'),
                                       ('lower',start+10**9,'stage_cpu_sample_gap'),
                                       ('upper',start+5*10**9,'stage_cpu_sample_gap'),
                                       ('interior',start+3*10**9,'stage_cpu_sample_gap')]:
            with self.subTest(case=case):
                (self.trial/'cpu_samples.csv').write_bytes(samples)
                radius = 200_000_000 if case=='interior' else 60_000_000
                def remove(rows):
                    rows[:] = [row for row in rows if not (row['stage']=='0' and
                        (row['phase']=='favor_a' if target is None else abs(int(row['begin_ns'])-target)<radius))]
                result = self.mutate('cpu_samples.csv',remove)
                self.assertFalse(result['passed'])
                self.assertIn(violation,result['violations'])
                affected = next(p for p in result['phases'] if p['phase']=='favor_a')
                self.assertNotIn('shares',affected)

    def test_samples_must_belong_to_the_registered_stage(self):
        def change(rows):
            one_worker = rows[0]['tid']
            for sample in rows:
                sample['tid'] = one_worker
        with self.assertRaisesRegex(ValueError, 'CPU sample TID .* is not registered for stage'):
            self.mutate('cpu_samples.csv',change)

    def test_mixed_publication_is_rejected(self):
        def change(rows):
            e = next(r for r in rows if r['reason']=='0')
            e['updated_mono_ns'] = str(int(e['updated_mono_ns'])+1)
        result = self.mutate('kernel.csv',change)
        self.assertFalse(result['passed'])
        self.assertIn('mixed_kernel_tuple',result['violations'])

    def test_missing_kernel_event_is_rejected(self):
        result = self.mutate('kernel.csv',lambda rows:rows.pop())
        self.assertFalse(result['passed'])
        self.assertIn('stopping_trace_count',result['violations'])

    def test_wrong_effective_weight_is_rejected(self):
        def change(rows):
            next(r for r in rows if r['reason']=='0')['effective_weight'] = '1001'
        result = self.mutate('kernel.csv',change)
        self.assertFalse(result['passed'])
        self.assertIn('effective_weight_or_reason',result['violations'])

    def test_missing_phase_is_rejected(self):
        result = self.mutate('phases.csv',lambda rows:rows.pop())
        self.assertFalse(result['passed'])
        self.assertIn('incomplete_phase_sequence',result['violations'])

    def test_equal_recovery_cannot_reuse_the_opening_interval(self):
        def repeat_baseline(rows):
            opening = next(row for row in rows if row['phase'] == 'equal_before')
            recovery = next(row for row in rows if row['phase'] == 'equal_after')
            recovery.update(start_ns=opening['start_ns'], end_ns=opening['end_ns'])

        result = self.mutate('phases.csv', repeat_baseline)
        self.assertFalse(result['passed'])
        self.assertIn('phase_time_order', result['violations'])
        self.assertNotIn('equal_after', [row['phase'] for row in result['phases']])

    def test_equal_recovery_requires_prescribed_weights_even_when_readbacks_agree(self):
        weights = {'w_a':'1001', 'w_b':'999', 'w_c':'1000'}
        readback = {key.replace('w_', 'readback_'):value for key, value in weights.items()}
        changed_epochs = set()

        def change_publications(rows):
            for row in rows:
                if row['phase'] == 'equal_after':
                    row.update(weights, **readback)
                    changed_epochs.add(row['epoch'])

        def change_kernel_reads(rows):
            for row in rows:
                if row['epoch'] in changed_epochs:
                    row.update(weights)
                    row['effective_weight'] = weights['w_'+'abc'[int(row['stage'])]]

        self.edit_rows('publications.csv', change_publications)
        self.edit_rows('kernel.csv', change_kernel_reads)
        result = self.mutate('phases.csv', lambda rows: next(
            row for row in rows if row['phase'] == 'equal_after').update(weights))
        self.assertFalse(result['passed'])
        self.assertEqual(result['violations'], {'wrong_phase_weights':1})

    def test_short_steps_do_not_count_as_four_settled_seconds(self):
        def shorten(rows):
            for row in rows:
                if row['phase'] != 'expiry':
                    row['end_ns'] = str(int(row['start_ns']) + 2_000_000_000)

        result = self.mutate('phases.csv', shorten)
        self.assertFalse(result['passed'])
        self.assertEqual(result['violations']['short_step_phase'], 4)
        self.assertTrue(all('shares' not in phase for phase in result['phases']))

    def test_cli_rejects_partial_suite_before_plotting(self):
        (self.root/'protocol.json').write_text(json.dumps({'suite': 'steps', 'repetitions': 3, 'worker_cpu': 1}))
        plot = self.root/'shares.png'
        script = Path(__file__).with_name('analyze_weight_step.py')
        command = [sys.executable, str(script), str(self.root), '--plot', str(plot)]
        for trials_present in (1, 0):
            with self.subTest(trials_present=trials_present):
                result = subprocess.run(command, capture_output=True, text=True, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('requires these trial directories', result.stderr)
                self.assertFalse(plot.exists())
            if trials_present:
                self.trial.rename(self.root/'saved-trial')


class ValidationLockTests(unittest.TestCase):
    def test_attach_and_userspace_runs_share_a_lock_in_both_directions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with patch.multiple('weight_step', SCHEDULER_LOCK=root/'attach.lock', USERSPACE_LOCK_DIR=root):
                for first_attaches in (False, True):
                    with self.subTest(first_attaches=first_attaches), validation_lock(attach=first_attaches):
                        with self.assertRaisesRegex(BlockingIOError, 'bpos-userspace-validation'):
                            with validation_lock(attach=not first_attaches):
                                self.fail('second run entered while the first held the CPU lock')


if __name__ == '__main__':
    unittest.main()
