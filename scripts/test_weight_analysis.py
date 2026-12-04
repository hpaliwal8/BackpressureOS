"""Guard the independent analysis against corrupted or incomplete evidence.

The saved run is a fixture, not a fresh privileged experiment. Mutate one item
at a time in a temporary copy; never modify archived evidence.
"""
import csv
import json
from pathlib import Path
import tarfile
import tempfile
import unittest

from analyze_weight_step import analyze_trial, interpolate

FIXTURE = Path(__file__).parent/'fixtures/weight-step-trial-01.tar.gz'
INPUTS = ('publications.csv','kernel.csv','cpu_samples.csv','phases.csv',
          'workers.csv','loader.log','state.jsonl')


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.trial = Path(temp.name)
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

    def mutate(self, file, change):
        path = self.trial/file
        with path.open() as f:
            reader = csv.DictReader(f)
            fields, rows = reader.fieldnames, list(reader)
        change(rows)
        with path.open('w') as f:
            writer = csv.DictWriter(f,fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        return analyze_trial(self.trial,'steps',1)

    def test_saved_trace_passes(self):
        result = analyze_trial(self.trial,'steps',1)
        self.assertTrue(result['passed'],json.dumps(result['violations']))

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


if __name__ == '__main__':
    unittest.main()
