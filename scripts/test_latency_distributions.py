"""Synthetic journal/CDF tests; no held-out outcomes or workloads are read."""
import copy
import csv
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from plot_latency_distributions import (GRID_POINTS, MODES, REGIMES, cdf_rows,
                                        digest, export, latency_grid, load_run, render)
from test_diagnostic_summary import design, trace_record
from test_integration_analysis import read_rows, write_csv


def synthetic_cdfs():
    source,_=design('/synthetic-not-heldout')
    values={}
    for record in source['runs']:
        scale=10**REGIMES.index(record['regime'])
        # Unequal request counts make pooled-request weighting demonstrably wrong.
        values[record['id']]=[1000000*scale] if record['block']<=15 else [100000000*scale]*9
    return source,values


class LatencyDistributionTests(unittest.TestCase):
    def test_raw_fixture_exact_latency_and_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            run,record=trace_record(directory)
            values,metadata,hashes=load_run(record,run)
            self.assertEqual(values,[100000000,100000000])
            self.assertEqual(metadata['completed_requests'],2)
            self.assertEqual(metadata['zero_latency_requests'],0)
            self.assertEqual(metadata['sorted_latency_ns_sha256'],
                             hashlib.sha256(b'100000000\n100000000\n').hexdigest())
            self.assertEqual(hashes['requests.arrivals.csv'],digest(run/'requests.arrivals.csv'))

    def test_changed_or_unhashed_journal_refused(self):
        for case in ('changed','unhashed','count'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                run,record=trace_record(directory)
                if case=='changed':
                    with (run/'requests.arrivals.csv').open('a') as stream:stream.write('\n')
                elif case=='unhashed':del record['input_sha256']['requests.arrivals.csv']
                else:record['secondary']['completed_requests']+=1
                with self.assertRaises(ValueError):load_run(record,run)

    def test_missing_duplicate_negative_and_zero_requests(self):
        for case in ('missing','duplicate','negative','zero'):
            with self.subTest(case=case), tempfile.TemporaryDirectory() as directory:
                run,record=trace_record(directory)
                path=run/'requests.completions.csv';rows=read_rows(path)
                if case=='missing':rows.pop()
                elif case=='duplicate':rows[1]['id']=rows[0]['id']
                elif case=='negative':rows[0]['finished_ns']=999999999
                else:rows[0]['finished_ns']=1000000000
                write_csv(path,rows);record['input_sha256'][path.name]=digest(path)
                if case=='zero':
                    values,metadata,_=load_run(record,run)
                    self.assertEqual(values,[0,100000000])
                    self.assertEqual(metadata['zero_latency_requests'],1)
                else:
                    with self.assertRaises(ValueError):load_run(record,run)

    def test_log_grid_keeps_full_tail_and_exact_endpoints(self):
        maximum=10**15+7
        grid,info=latency_grid([[1,2,3],[4,maximum]])
        self.assertEqual(len(grid),GRID_POINTS)
        self.assertEqual(grid[0][0],1)
        self.assertEqual(grid[-1][0],maximum)
        self.assertEqual(info['max_latency_ns'],maximum)
        self.assertEqual(info['axis_scale'],'log')
        self.assertTrue(all(a[0]<=b[0] for a,b in zip(grid,grid[1:])))

    def test_zero_and_constant_support_have_explicit_untrimmed_handling(self):
        grid,info=latency_grid([[0,10],[20]])
        self.assertEqual(grid[0],(0,'zero_endpoint'))
        self.assertEqual(len(grid),301)
        self.assertEqual(info['positive_log_grid_points'],300)
        self.assertEqual(info['axis_scale'],'symlog')
        grid,info=latency_grid([[0],[0,0]])
        self.assertEqual(grid,[(0,'zero_endpoint')])
        self.assertEqual(info['axis_scale'],'linear')
        self.assertEqual(info['positive_log_grid_points'],0)
        grid,info=latency_grid([[5],[5,5]])
        self.assertEqual(len(grid),300)
        self.assertTrue(all(point==(5,'positive_log') for point in grid))
        self.assertTrue(info['degenerate_positive_support'])

    def test_cdfs_average_runs_equally_and_reach_all_outliers(self):
        source,values=synthetic_cdfs();rows,grids=cdf_rows(values,source['runs'])
        self.assertEqual(len(rows),3*7*300)
        selected=[row for row in rows if row['regime']=='quiet' and row['mode']=='full']
        self.assertEqual(selected[100]['mean_per_run_cdf'],.5)
        self.assertNotEqual(selected[100]['mean_per_run_cdf'],.1)  # pooled requests
        self.assertEqual(selected[100]['min_run_cdf'],0)
        self.assertEqual(selected[100]['max_run_cdf'],1)
        self.assertAlmostEqual(selected[100]['between_run_cdf_sd'],(7.5/29)**.5)
        self.assertEqual(selected[-1]['mean_per_run_cdf'],1)
        self.assertEqual(selected[-1]['min_run_cdf'],1)
        self.assertEqual({row['n_runs'] for row in rows},{30})
        self.assertNotEqual(grids['quiet']['max_latency_ns'],grids['contended']['max_latency_ns'])

    def test_missing_whole_run_refused_even_when_other_groups_complete(self):
        source,values=synthetic_cdfs();source['runs'].pop()
        with self.assertRaisesRegex(ValueError,'exactly 30 whole runs'):
            cdf_rows(values,source['runs'])

    def test_incomplete_export_refused_before_raw_reads(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source,plan=design(root);source['complete']=False
            (root/'analysis.json').write_text(json.dumps(source));(root/'plan.json').write_text(json.dumps(plan))
            with patch('plot_latency_distributions.load_run') as reader:
                with self.assertRaisesRegex(ValueError,'complete, issue-free'):
                    export(root/'analysis.json',root/'plan.json',root/'out')
                reader.assert_not_called()
            self.assertFalse((root/'out').exists())

    def test_export_preserves_all_630_planned_records_and_final_hashes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source,plan=design(root)
            (root/'plan.json').write_text(json.dumps(plan));source['plan_sha256']=digest(root/'plan.json')
            (root/'analysis.json').write_text(json.dumps(source));visited=[]
            def load(record,run):
                visited.append(record['id'])
                return [1,100],{**{key:record[key] for key in ('id','block','regime','mode')},
                                'completed_requests':2,'zero_latency_requests':0},{'synthetic.csv':'a'*64}
            with patch('plot_latency_distributions.load_run',side_effect=load), \
                    patch('plot_latency_distributions.render',return_value={'test_render_stub':True}):
                result=export(root/'analysis.json',root/'plan.json',root/'out')
            self.assertEqual(visited,[row['id'] for row in plan['runs']])
            self.assertEqual(result['included_runs'],630)
            self.assertEqual(result['excluded_requests'],0)
            self.assertEqual(result['run_order'],visited)
            for name,expected in result['artifact_sha256'].items():self.assertEqual(digest(root/'out'/name),expected)
            hashes=json.loads((root/'out'/'input-hashes.json').read_text())
            self.assertEqual(len(hashes['run_journal_sha256']),630)
            self.assertEqual(hashes['plan_sha256'],digest(root/'plan.json'))
            with self.assertRaises(FileExistsError):export(root/'analysis.json',root/'plan.json',root/'out')

    def test_synthetic_render_with_zero_and_all_zero_panels(self):
        try:import matplotlib
        except ImportError:self.skipTest('matplotlib unavailable; use analysis venv for rendering check')
        source,values=synthetic_cdfs()
        for record in source['runs']:
            if record['regime']=='contended':values[record['id']]=[0,*values[record['id']]]
            elif record['regime']=='queue_building':values[record['id']]=[0,0]
        rows,grids=cdf_rows(values,source['runs'])
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)
            metadata=render(rows,grids,path,test_label='Synthetic CDF rendering test — not experimental evidence')
            self.assertGreater((path/'latency-cdfs.pdf').stat().st_size,1000)
            self.assertGreater((path/'latency-cdfs.png').stat().st_size,1000)
            self.assertEqual(metadata['minimum_font_points'],8)


if __name__=='__main__':unittest.main()
