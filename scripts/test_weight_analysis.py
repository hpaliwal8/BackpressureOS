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

from analyze_weight_step import analyze_trial, dispatch_paths, exhausted_switch_service, interpolate, target_shares
from analyze_integration import check_cpu_charges, kernel_trace_counts
from weight_step import validation_lock

FIXTURE = Path(__file__).parent/'fixtures/weight-step-trial-01.tar.gz'
INPUTS = ('publications.csv','kernel.csv','cpu_samples.csv','phases.csv',
          'workers.csv','loader.log','state.jsonl')


class CpuChargeTests(unittest.TestCase):
    def test_debt_carries_across_physical_runs_and_wraps_per_tid(self):
        def interval(tid, start, entry):
            return dict(tid=tid, renewed=0, runnable=1, effective_weight=1000,
                        exec_start_ns=start, exec_stop_ns=start+10, vtime_before=entry,
                        vtime_after=(entry+10) % (1<<64), resume_cpu_ns=0, resume_vtime_before=entry,
                        slice_ns=1_000_000, remaining_slice_ns=0)
        previous = interval(10, 0, (1<<64)-15)
        other = interval(11, 0, 5000)
        following = interval(10, 10, 3)  # Forward clamp across zero.
        summary, issues = check_cpu_charges([previous, other, following], required=True)
        self.assertFalse(issues)
        self.assertEqual(summary['vtime_return_checks'], 1)
        # The delayed CPU charge can hide a reset if only vtime_before is compared.
        first = dict(interval(10, 0, 0), runnable=0)
        reset = dict(interval(10, 30, 20), resume_vtime_before=0, resume_cpu_ns=20)
        for trace in ([first, other, reset], [interval(10, 0, 500), interval(10, 10, 0)]):
            summary, issues = check_cpu_charges(trace, required=True)
            self.assertEqual(summary['vtime_regressions'], 1)
            self.assertEqual([i['code'] for i in issues], ['kernel_vtime_regressed_on_return'])

    def test_exhausted_grant_duration_excludes_renewals_blocks_and_partial_intervals(self):
        event = dict(read_begin_ns=11, runnable=1, renewed=0, slice_ns=1_000_000, remaining_slice_ns=0,
                     exec_start_ns=100, exec_stop_ns=2_000_100)
        other = [dict(event, **update) for update in
                 ({'read_begin_ns':9}, {'renewed':1}, {'runnable':0}, {'remaining_slice_ns':1}, {'slice_ns':20_000_000})]
        summary = exhausted_switch_service([event, *other], 10)
        self.assertEqual((summary['intervals'], summary['median_cpu_ns'], summary['at_least_1_5_ms']),
                         (1, 2_000_000, 1))
        self.assertIsNone(exhausted_switch_service(other, 10)['median_cpu_ns'])

    def test_renewal_is_one_physical_run_across_two_intervals(self):
        e = dict(tid=10, custom_enqueue=0, start_ns=100, stop_ns=120, slice_ns=1000, renewed=1)
        path = dispatch_paths([e, dict(e, start_ns=122, stop_ns=160, renewed=0)])['without_custom_enqueue']
        self.assertEqual((path['runs'], path['accounting_intervals'], path['actual_run_ms']), (1, 2, 60/1e6))

    def test_each_worker_must_match_independent_bracketed_cpu_reads(self):
        identities = {10: 0, 11: 1, 12: 2}
        events = [dict(tid=tid, start_ns=10*i, stop_ns=10*i+5, exec_start_ns=100+i*5,
                       exec_stop_ns=105+i*5, vtime_before=i*5, vtime_after=i*5+5,
                       effective_weight=1000, slice_ns=1_000_000, remaining_slice_ns=0)
                  for tid in identities for i in range(3)]
        # The acquisition spans the middle interval. Its counter can be anywhere inside it.
        obs = [dict(tid=tid, healthy=1, worker_state=2, time_ns=8, observation_duration_ns=8, cpu_ns=109)
               for tid in identities]
        def check(rows=events, samples=obs):
            return check_cpu_charges(rows, required=True, observations=samples, tid_to_stage=identities)
        self.assertTrue(check()[0]['verified'])
        changed = [dict(e, exec_start_ns=100, exec_stop_ns=100, vtime_after=e['vtime_before'])
                   if e['tid'] == 12 else e for e in events]
        summary, issues = check(changed)
        self.assertFalse(summary['verified'])
        self.assertEqual([(i['tid'], i['outside_bounds']) for i in issues], [(12, 1)])
        shifted = [dict(e, exec_start_ns=1000+i, exec_stop_ns=1005+i)
                   if e['tid'] == 12 else e for i,e in enumerate(events)]
        self.assertGreater(check(shifted)[1][0]['counter_discontinuities'], 0)
        self.assertEqual(check(samples=obs[:-1])[1][0]['compared'], 0)
        # A terminal self-read can be republished later and cannot bracket a live sample.
        self.assertEqual(check(samples=[dict(o, worker_state=4) for o in obs])[1][0]['compared'], 0)
        self.assertEqual(check(samples=[dict(o, time_ns=29) for o in obs])[1][0]['unbracketed'], 1)

    def test_renewal_and_actual_stop_counts_and_shared_counter_boundary(self):
        log = ('enqueue_callbacks=1 running_callbacks=1 dispatch_callbacks=2 moved=1 stopping_callbacks=1 '
               'event_drops=0 storage_failures=0 bypass_running=0 renewals=1')
        first = dict(tid=10, cpu=1, read_begin_ns=1, stop_ns=10, exec_start_ns=11, exec_stop_ns=21,
                     vtime_before=0, vtime_after=5, effective_weight=2000, slice_ns=1_000_000,
                     remaining_slice_ns=0, runnable=1, renewed=1)
        last = dict(first, renewed=0, read_begin_ns=11, stop_ns=50, exec_start_ns=21, exec_stop_ns=41,
                    vtime_before=5, vtime_after=45, effective_weight=500)
        self.assertTrue(kernel_trace_counts(log, [first,last], True)[1])
        self.assertTrue(check_cpu_charges([first,last], required=True)[0]['verified'])
        self.assertFalse(kernel_trace_counts(log, [first,first], True)[1])
        self.assertFalse(kernel_trace_counts(log.split(' renewals')[0], [last], True)[1])
        self.assertFalse(kernel_trace_counts(log, [dict(first,runnable=0),last], True)[1])
        self.assertFalse(check_cpu_charges([first,dict(last,vtime_before=6,vtime_after=46)], required=True)[0]['verified'])
        self.assertFalse(check_cpu_charges([first], required=True)[0]['verified'])

    def test_blocked_tail_is_charged_once_at_previous_weight_after_wakeup_clamp(self):
        old = dict(tid=10, runnable=0, exec_start_ns=5, exec_stop_ns=25, vtime_before=3, vtime_after=13,
                   effective_weight=2000, resume_cpu_ns=0, resume_vtime_before=3, slice_ns=1_000_000,
                   remaining_slice_ns=999980)
        new = dict(old, runnable=1, exec_start_ns=35, exec_stop_ns=45, effective_weight=500,
                   resume_cpu_ns=10, resume_vtime_before=95, vtime_before=100, vtime_after=120)
        summary, issues = check_cpu_charges([old, new], required=True, require_resume=True)
        self.assertEqual(issues, [])
        self.assertEqual((summary['cpu_service_ns'], summary['resume_cpu_ns']), (40, 10))
        for a,b in [(old, dict(new, resume_cpu_ns=0)), (dict(old, runnable=1), new),
                    (old, dict(new, vtime_before=115, vtime_after=135))]:
            self.assertEqual(check_cpu_charges([a,b], required=True)[1][0]['code'],
                             'kernel_resume_charge_mismatch')
        self.assertFalse(check_cpu_charges([{k:v for k,v in old.items() if k != 'resume_cpu_ns'}],
                                           required=True, require_resume=True)[0]['verified'])

    def test_active_weight_normalization_and_slice_bound(self):
        self.assertEqual(target_shares('pair_favor_a', [2000, 500, 500]), [.8, .2, 0])
        self.assertEqual(target_shares('three_favor_b', [450, 2100, 450]), [.15, .7, .15])
        row = dict(exec_start_ns=1, exec_stop_ns=101, vtime_before=0, vtime_after=100,
                   effective_weight=1000, slice_ns=1_000_000, remaining_slice_ns=1, tid=7)
        for field in ('slice_ns', 'remaining_slice_ns'):
            revised = {**row, field: 20_000_000}
            self.assertFalse(check_cpu_charges([revised], required=True)[1])
            self.assertEqual(check_cpu_charges([revised], required=True, bounded_slices=True)[1][0]['code'],
                             'kernel_slice_exceeds_bound')

    def test_cpu_delta_exceeds_slice_and_vtime_wraps(self):
        row = {'exec_start_ns': 17, 'exec_stop_ns': 3_000_000_021,
               'vtime_before': 2**64 - 1, 'vtime_after': 2_000_000_001,
               'effective_weight': 1500, 'slice_ns': 1_000_000,
               'remaining_slice_ns': 0, 'start_ns': 10, 'stop_ns': 999, 'tid': 23}
        summary, issues = check_cpu_charges([row], required=True)
        self.assertEqual(issues, [])
        self.assertTrue(summary['verified'])
        self.assertEqual(summary['cpu_service_ns'], 3_000_000_004)
        row['vtime_after'] = (row['vtime_before'] + (999 - 10) * 1000 // 1500) % 2**64
        _, issues = check_cpu_charges([row], required=True)
        self.assertEqual(issues[0]['code'], 'kernel_vtime_charge_mismatch')

    def test_partial_and_legacy_counter_schemas(self):
        legacy = {'tid': 1}
        summary, issues = check_cpu_charges([legacy], required=False)
        self.assertFalse(summary['verified'])
        self.assertFalse(issues)
        self.assertEqual(check_cpu_charges([legacy], required=True)[1][0]['code'],
                         'missing_kernel_cpu_charge')
        partial = {**legacy, 'exec_start_ns': 0}
        self.assertEqual(check_cpu_charges([partial], required=False)[1][0]['code'],
                         'invalid_kernel_cpu_charge')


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
        self.assertFalse(result['kernel_cpu_charge']['available'])
        revised = analyze_trial(self.trial, 'steps', 1, require_cpu_charge=True)
        self.assertIn('missing_kernel_cpu_charge', revised['violations'])

    def test_allocation_probe_checks_each_posix_clock_against_its_kernel_trace(self):
        path = self.trial/'kernel.csv'
        with path.open() as stream:
            events = list(csv.DictReader(stream))
        cpu, vtime = {}, {}
        for event in events:
            tid = event['tid']
            start, before = cpu.get(tid, 0), vtime.get(tid, 0)
            ran = 0 if event['stage'] == '2' else 1000
            cpu[tid] = start + ran
            vtime[tid] = before + ran * 1000 // int(event['effective_weight'])
            event.update(exec_start_ns=start, exec_stop_ns=cpu[tid], vtime_before=before, vtime_after=vtime[tid])
        with path.open('w', newline='') as stream:
            writer=csv.DictWriter(stream, fieldnames=list(events[0]))
            writer.writeheader()
            writer.writerows(events)
        result=analyze_trial(self.trial, 'steps', require_cpu_charge=True)
        self.assertEqual(set(result['violations']), {'kernel_worker_cpu_unverified'})
        worker=next(w for w in result['kernel_cpu_charge']['workers'].values() if w['stage']==2)
        self.assertEqual(worker['cpu_service_ns'], 0)
        self.assertGreater(worker['outside_bounds'], 0)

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
