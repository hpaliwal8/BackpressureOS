"""M3 workload identity and independent finite-trace metric regressions."""
from argparse import Namespace
import csv
import hashlib
import json
from pathlib import Path
import random
import signal
import tempfile
import unittest
from unittest.mock import Mock, patch

import run_pipeline
from analyze_pipeline import (ADMISSION_FIELDS, ARRIVAL_FIELDS, COMPLETION_FIELDS, analyze,
                              clipped_area_ns, sweep_area_ns, sweep_occupancy_ns)
from workload_manifest import (FIELDS, ITERATIONS, MAX_OPS_PER_MS, MAX_STAGE_ITERATIONS,
                               csv_bytes, frozen_cohorts, frozen_windows_match, generate, load_manifest, write_manifest)
from validate_pipeline import (arrivals_match_manifest, cold_start_verified, counter_monotonicity,
                               fallback_checks, observation_summary, snapshot_coherence, source_fallback_checks)


def write_csv(path, fields, rows):
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


class ManifestTests(unittest.TestCase):
    def test_frozen_schedule_stage_work_and_transition_alignment(self):
        cfg=dict(rates={'test':'2.5'},phase_seconds=2,phases=3,jitter_fraction='.1',
                 ops_per_ms=3,window_ns=1_500_000_000)
        rows=generate(3,'2.5',2,3,28,'.1')
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'manifest.csv'
            path.write_bytes(csv_bytes(rows))
            cohorts=frozen_cohorts(path,cfg,'test')
            self.assertEqual(cohorts,[(0,0,0),(1,5,2_000_000_000),(2,10,4_000_000_000)])
            with self.assertRaisesRegex(ValueError, 'omits a scored bottleneck change'):
                frozen_cohorts(path,dict(cfg, require_full_bottleneck_rotation=True),'test')
            for index,change in [(5,{'offset_ns':2_000_000_001}), (1,{'offset_ns':500_000_000}),
                                 (1,{'iterations_a':9,'iterations_b':6}), (4,{'phase':1})]:
                changed=list(rows)
                changed[index]=rows[index] | change
                path.write_bytes(csv_bytes(changed))
                with self.assertRaises(ValueError):
                    frozen_cohorts(path,cfg,'test')
        windows=[dict(phase=p,arrival_id=i,start_ns=t+100,end_ns=t+100+cfg['window_ns']) for p,i,t in cohorts[1:]]
        completion=dict(status='complete',window_ns=cfg['window_ns'],replay_start_ns=100,
                        primary=dict(transition_count=2,windows_overlap=False,transitions=windows))
        self.assertTrue(frozen_windows_match(cohorts,completion))
        windows[1]['start_ns']+=1
        self.assertFalse(frozen_windows_match(cohorts,completion))

    def test_deterministic_jitter_preserves_work_and_phase_boundaries(self):
        first = generate(123, rate="17.3", phase_seconds="5", phases=6, seed=88, jitter_fraction="0.4")
        same = generate(123, rate="17.3", phase_seconds="5", phases=6, seed=88, jitter_fraction="0.4")
        other = generate(123, rate="17.3", phase_seconds="5", phases=6, seed=89, jitter_fraction="0.4")
        self.assertEqual(csv_bytes(first), csv_bytes(same))
        self.assertNotEqual(csv_bytes(first), csv_bytes(other))
        self.assertEqual(len(first), 6 * 87)
        self.assertEqual({sum(r[k] for k in ITERATIONS) for r in first}, {9 * 123})
        for phase in range(6):
            rows = [r for r in first if r["phase"] == phase]
            self.assertEqual(rows[0]["offset_ns"], phase * 5_000_000_000)
            self.assertLess(rows[-1]["offset_ns"], (phase + 1) * 5_000_000_000)
        self.assertTrue(all(a["offset_ns"] < b["offset_ns"] for a, b in zip(first, first[1:])))

    def test_decimal_rate_uses_exact_integer_arrivals(self):
        rows = generate(100, rate="2.5", phase_seconds="1", phases=2)
        self.assertEqual([r["offset_ns"] for r in rows], [0,400_000_000,800_000_000,1_000_000_000,1_400_000_000,1_800_000_000])

    def test_generation_rejects_invalid_parameters(self):
        for config in [{"ops_per_ms":0}, {"ops_per_ms":1,"rate":"0"},
                       {"ops_per_ms":1,"phases":0}, {"ops_per_ms":1,"jitter_fraction":"0.5"},
                       {"ops_per_ms":1,"phase_seconds":"0.0000000001"}]:
            with self.subTest(config=config), self.assertRaises(ValueError):
                generate(**config)

    def test_stage_iteration_limit_matches_replay(self):
        rows = generate(MAX_OPS_PER_MS, rate="1", phase_seconds="1", phases=1)
        self.assertEqual(rows[0]['iterations_c'], MAX_STAGE_ITERATIONS)
        with self.assertRaisesRegex(ValueError, 'ops-per-ms'):
            generate(MAX_OPS_PER_MS+1, rate="1", phase_seconds="1", phases=1)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"work.csv"
            rows[0]['iterations_c'] += 1
            write_csv(path, FIELDS, rows)
            with self.assertRaisesRegex(ValueError, 'stage operation count'):
                load_manifest(path)

    def test_hash_roundtrip_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"work.csv"
            rows = generate(100,rate="2",phase_seconds="2",phases=3)
            metadata = write_manifest(path,rows,{"test":True})
            self.assertEqual(load_manifest(path),rows)
            self.assertEqual(metadata["sha256"],hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(metadata,json.loads(path.with_suffix(".json").read_text()))
            with self.assertRaises(FileExistsError):
                write_manifest(path,rows,{})

    def test_manifest_validation_rejects_coverage_work_and_schema_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"work.csv"
            changes = [lambda r:r[1].update(id=3), lambda r:r[1].update(offset_ns=0),
                       lambda r:r[1].update(iterations_a=0), lambda r:r[1].update(iterations_a=999),
                       lambda r:r[0].update(phase=1)]
            for change in changes:
                rows = generate(100,rate="2",phase_seconds="2",phases=2)
                change(rows)
                write_csv(path,FIELDS,rows)
                with self.assertRaises(ValueError):
                    load_manifest(path)
            path.write_text("id,offset_ns\n0,0\n")
            with self.assertRaises(ValueError):
                load_manifest(path)


class AreaTests(unittest.TestCase):
    def test_exact_overlap_handles_shared_endpoints_zero_lifetimes_and_clipping(self):
        lifetimes=[(0,10),(10,20),(3,7),(5,5),(4,6)]
        self.assertEqual(sweep_occupancy_ns(lifetimes,0,20),(26,4))
        self.assertEqual(sweep_occupancy_ns(lifetimes,4,6),(6,2))
        self.assertEqual(sweep_occupancy_ns(lifetimes,10,10),(0,0))

    def test_carry_in_carry_out_exact_boundaries_and_zero_duration(self):
        lifetimes = [(0,30),(12,15),(2,10),(20,35),(10,20),(15,15)]
        self.assertEqual(clipped_area_ns(lifetimes,10,20),23)
        self.assertEqual(sweep_area_ns(lifetimes,10,20),23)
        self.assertEqual(clipped_area_ns(lifetimes,20,20),0)
        self.assertEqual(sweep_area_ns(lifetimes,20,20),0)
        self.assertEqual(sweep_area_ns(lifetimes,40,50),0)

    def test_independent_event_sweep_matches_clipping_and_full_drain(self):
        rng = random.Random(901)
        lifetimes = []
        for _ in range(100):
            start = rng.randrange(0,10000)
            lifetimes.append((start,start+rng.randrange(0,6000)))
        for _ in range(200):
            start = rng.randrange(0,16000)
            end = start + rng.randrange(0,5000)
            # Endpoints partition the time line: midpoint occupancy is constant
            # in each segment, providing a third independent calculation.
            points = sorted({start,end,*[t for pair in lifetimes for t in pair if start < t < end]})
            occupancy_area = sum((b-a)*sum(2*x <= a+b < 2*y for x,y in lifetimes)
                                 for a,b in zip(points,points[1:]))
            self.assertEqual(sweep_area_ns(lifetimes,start,end),occupancy_area)
            self.assertEqual(clipped_area_ns(lifetimes,start,end),occupancy_area)
        self.assertEqual(sweep_area_ns(lifetimes,0,20000),sum(end-start for start,end in lifetimes))


class TraceTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.manifest_path = self.root/"work.csv"
        self.arrivals_path = self.root/"arrivals.csv"
        self.completions_path = self.root/"completions.csv"
        self.manifest = generate(100,rate="2",phase_seconds="2",phases=3)
        write_manifest(self.manifest_path,self.manifest,{})
        self.origin = 9_000_000_000
        self.arrivals = [{"id":r["id"],"phase":r["phase"],"intended_ns":self.origin+r["offset_ns"],
                          **{k:r[k] for k in ITERATIONS}} for r in self.manifest]
        self.completions = [{"id":r["id"],"finished_ns":r["intended_ns"] + (3_000_000_000 if r["id"]%4==0 else 700_000_000)} for r in self.arrivals]
        self.save()

    def save(self):
        write_csv(self.arrivals_path,ARRIVAL_FIELDS,self.arrivals)
        write_csv(self.completions_path,COMPLETION_FIELDS,self.completions)

    def result(self, **kwargs):
        return analyze(self.manifest_path,self.arrivals_path,self.completions_path,**kwargs)

    def codes(self, result):
        return {issue["code"] for issue in result["issues"]}

    def test_complete_run_uses_offered_transition_windows(self):
        result = self.result()
        self.assertEqual(result["status"],"complete")
        self.assertTrue(result["drained"])
        self.assertEqual(result["replay_start_ns"],self.origin)
        self.assertEqual(result["primary"]["transition_count"],2)
        lifetimes = [(a["intended_ns"],d["finished_ns"]) for a,d in zip(self.arrivals,self.completions)]
        areas = []
        for phase, offset in [(1,2_000_000_000),(2,4_000_000_000)]:
            start = self.origin+offset
            area = sum(max(0,min(d,start+1_500_000_000)-max(a,start)) for a,d in lifetimes)
            observed = next(t for t in result["primary"]["transitions"] if t["phase"]==phase)
            self.assertEqual(observed["start_ns"],start)
            self.assertEqual(observed["area_request_ns"],area)
            areas.append(area)
        self.assertEqual(result["primary"]["mean_transition_area_request_ms"],sum(areas)/2/1_000_000)
        self.assertEqual(result["secondary"]["full_area_request_ns"],sum(d-a for a,d in lifetimes))
        self.assertEqual(result["secondary"]["sum_latency_ns"],result["secondary"]["full_area_request_ns"])

    def test_completion_rows_may_arrive_in_any_order(self):
        baseline = self.result()["primary"]
        self.completions.reverse()
        self.save()
        self.assertEqual(self.result()["primary"],baseline)

    def test_admission_delays_are_checked_without_moving_primary_clock(self):
        baseline = self.result()["primary"]
        path = self.root / "admissions.csv"
        rows = [dict(id=r["id"], attempted_ns=r["intended_ns"]+40, admitted_ns=r["intended_ns"]+50)
                for r in self.arrivals]
        self.assertEqual(self.result(require_admissions=True)["status"], "invalid")
        write_csv(path, ADMISSION_FIELDS, rows)
        checked = self.result(require_admissions=True)
        self.assertEqual(checked["status"], "complete")
        self.assertEqual(checked["primary"], baseline)
        self.assertEqual(checked["admission_timing"]["intended_to_attempt_ns"]["max"], 40)
        self.assertEqual(checked["admission_timing"]["attempt_to_admission_ns"]["max"], 10)
        self.assertEqual(checked["input_sha256"]["admissions"], hashlib.sha256(path.read_bytes()).hexdigest())
        for change in ({"id": 0}, {"attempted_ns": 1}, {"admitted_ns": 0},
                       {"admitted_ns": self.completions[1]["finished_ns"]+1}, {"admitted_ns": ""}):
            with self.subTest(change=change):
                write_csv(path, ADMISSION_FIELDS, [rows[0], rows[1] | change, *rows[2:]])
                self.assertIn("invalid_admission_journal", self.codes(self.result()))

    def test_aborted_admission_retains_incomplete_trace(self):
        self.completions = self.completions[:1]
        self.save()
        rows = [dict(id=0, attempted_ns=self.origin, admitted_ns=self.origin+10),
                dict(id=1, attempted_ns=self.arrivals[1]["intended_ns"], admitted_ns=None)]
        path = self.root / "admissions.csv"
        write_csv(path, ADMISSION_FIELDS, rows)
        checked = self.result()
        self.assertEqual(checked["status"], "incomplete")
        self.assertEqual(checked["admission_timing"]["admitted_requests"], 1)
        write_csv(path, ADMISSION_FIELDS, [])
        self.assertEqual(self.result()["status"], "incomplete")
        self.assertIsNone(self.result()["admission_timing"])

    def test_truncated_completion_prefix_is_incomplete(self):
        self.completions = self.completions[:3]
        self.save()
        result = self.result()
        self.assertEqual(result["status"],"incomplete")
        self.assertTrue(result["valid_trace"])
        self.assertFalse(result["drained"])
        self.assertIsNone(result["primary"])
        self.assertIsNone(result["secondary"])
        self.assertEqual(result["coverage"]["missing_completion_ids"],list(range(3,len(self.manifest))))

    def test_truncated_arrivals_prefix_is_invalid_even_when_every_recorded_job_completed(self):
        self.arrivals = self.arrivals[:3]
        self.completions = self.completions[:3]
        self.save()
        result = self.result()
        self.assertEqual(result["status"],"invalid")
        self.assertIn("missing_arrival_ids",self.codes(result))
        self.assertIsNone(result["primary"])

    def test_incomplete_endpoint_distinguishes_future_arrivals(self):
        self.completions = []
        self.save()
        result = self.result(observation_end_ns=self.origin+500_000_000)
        self.assertEqual(result["status"],"incomplete")
        self.assertEqual(result["coverage"]["scheduled_by_endpoint"],2)
        self.assertEqual(result["coverage"]["not_yet_scheduled_at_endpoint"],10)
        self.assertEqual(result["coverage"]["unmatched_ids_scheduled_by_endpoint"],[0,1])
        self.assertIsNone(result["primary"])

    def test_duplicate_and_unknown_completion_ids_are_invalid(self):
        self.completions.extend([dict(self.completions[0]),{"id":99,"finished_ns":99_000_000_000}])
        self.save()
        result = self.result()
        self.assertEqual(result["status"],"invalid")
        self.assertIn("duplicate_completion_ids",self.codes(result))
        self.assertIn("unknown_completion_ids",self.codes(result))

    def test_work_and_arrival_changes_are_invalid(self):
        self.arrivals[1]["iterations_c"] += 1
        self.arrivals[2]["intended_ns"] += 100
        self.save()
        result = self.result()
        self.assertIn("workload_row_mismatch",self.codes(result))
        self.assertIn("arrival_schedule_mismatch",self.codes(result))
        self.assertEqual(result["status"],"invalid")

    def test_bad_timestamp_or_endpoint_is_invalid(self):
        self.completions[0]["finished_ns"] = self.origin-1
        self.save()
        result = self.result(observation_end_ns=self.origin)
        self.assertIn("invalid_completion_timestamp",self.codes(result))
        self.assertIn("completion_after_observation_endpoint",self.codes(result))

    def test_hash_and_metadata_mismatches_are_invalid(self):
        result = self.result(expected_manifest_sha256="0"*64)
        self.assertIn("manifest_hash_mismatch",self.codes(result))
        metadata = self.manifest_path.with_suffix(".json")
        data = json.loads(metadata.read_text())
        data["sha256"] = "0"*64
        metadata.write_text(json.dumps(data))
        self.assertIn("manifest_metadata_mismatch",self.codes(self.result()))

    def test_malformed_tail_and_empty_inputs_are_invalid(self):
        with self.completions_path.open("a") as stream:
            stream.write("2,\n")
        self.assertIn("input_error",self.codes(self.result()))
        self.arrivals_path.write_text("")
        self.assertIn("input_error",self.codes(self.result()))

    def test_no_transition_is_not_invented(self):
        self.manifest = generate(100,rate="2",phase_seconds="2",phases=1)
        self.manifest_path.write_bytes(csv_bytes(self.manifest))
        self.manifest_path.with_suffix(".json").unlink()
        self.arrivals = self.arrivals[:4]
        self.completions = self.completions[:4]
        self.save()
        result = self.result()
        self.assertEqual(result["status"],"complete")
        self.assertIsNone(result["primary"])


class PipelineRunnerTests(unittest.TestCase):
    def test_startup_interrupt_removes_telemetry_before_first_state_sample(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shared_memory = root/"shm"
            shared_memory.mkdir()
            schedstats = root/"schedstats"
            schedstats.write_text("0\n")
            manifest = root/"work.csv"
            manifest.write_bytes(csv_bytes(generate(1000, rate="10", phase_seconds="1", phases=2)))
            args = Namespace(output=root/"run", manifest=manifest, mode="linux",
                             capacity=8, worker_cpu=1, control_cpu=0, timeout=10,
                             static="1000,1000,1000", frozen="1,1,1.5",
                             profile_bpf=False, kill_controller_after_ms=0)
            for path in ("target/release/bpos-benchmark", "target/release/bpos-controller",
                         "crates/bpos-loader/target/release/bpos-loader", "bpf/build/scx_bpos.bpf.o"):
                binary = root/path
                binary.parent.mkdir(parents=True, exist_ok=True)
                binary.write_bytes(b"test binary")

            controller = Mock(returncode=0)
            controller.poll.return_value = 0
            benchmark = Mock(returncode=-signal.SIGINT)
            benchmark.poll.side_effect = [KeyboardInterrupt("startup interrupted"), None]
            telemetry = None

            def launch(argv, **kwargs):
                nonlocal telemetry
                if Path(argv[0]).name == "bpos-controller":
                    return controller
                telemetry = Path(argv[argv.index("--telemetry")+1])
                self.assertEqual(telemetry.parent.parent, shared_memory)
                telemetry.write_bytes(b"owned telemetry")
                return benchmark

            def stop_benchmark(timeout):
                self.assertTrue(telemetry.is_file())
                return benchmark.returncode

            benchmark.wait.side_effect = stop_benchmark
            disabled = {"state":"disabled", "ops":None}
            with (
                patch.multiple(run_pipeline, ROOT=root, SHARED_MEMORY=shared_memory, SCHEDSTATS=schedstats,
                               PINS=(), capture_source=Mock(), state=Mock(return_value=disabled)),
                patch.dict(run_pipeline.os.environ, clear=True),
                patch.object(run_pipeline.os, "sched_setaffinity"),
                patch.object(run_pipeline.signal, "signal"),
                patch.object(run_pipeline.subprocess, "Popen", side_effect=launch),
            ):
                result = run_pipeline.run(args)

            self.assertEqual(result["error"], "KeyboardInterrupt: startup interrupted")
            benchmark.send_signal.assert_called_once_with(signal.SIGINT)
            self.assertEqual(result["cleanup_errors"], [])
            self.assertFalse(telemetry.parent.exists())
            self.assertEqual((args.output/"state.jsonl").read_bytes(), b"")
            self.assertEqual((args.output/"manifest.csv").read_bytes(), manifest.read_bytes())


class ValidationEvidenceTests(unittest.TestCase):
    def test_source_fallback_counts_early_response_without_tolerating_stale_due_weights(self):
        fault = 1_000_000_000
        def row(offset, weight=1000, reason="source_missing"):
            return {"time_ns":str(fault+offset),"weight_a":str(weight),"weight_b":"1000","weight_c":"1000","health":reason}
        rows = [row(-10_000_000,600,"healthy"),row(10_000_000),row(249_485_649),row(270_115_852)]
        result = source_fallback_checks(rows,fault)
        self.assertTrue(result["fallback_all_due_ticks_equal"])
        self.assertTrue(result["fallback_within_ttl_plus_one_nominal_tick"])
        self.assertEqual(result["fallback_first_response_ns"],10_000_000)
        self.assertFalse(source_fallback_checks([row(270_000_001)],fault)["fallback_within_ttl_plus_one_nominal_tick"])
        for bad in [row(250_000_000,600,"observation_expired"),row(250_000_000,1000,"healthy")]:
            self.assertFalse(source_fallback_checks(rows+[bad],fault)["fallback_all_due_ticks_equal"])

    def test_counter_regression_has_no_tolerance_and_is_scoped_to_generation_and_stage(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"observations.csv"
            fields = ["time_ns","run_id","stage","cpu_ns","runnable_delay_ns","count","compute_cpu_ns"]
            rows = [{"time_ns":time,"run_id":9,"stage":stage,"cpu_ns":100+index,
                     "runnable_delay_ns":200+index,"count":300+index,"compute_cpu_ns":400+index}
                    for index,time in enumerate([100,200]) for stage in range(3)]
            write_csv(path,fields,rows)
            self.assertTrue(counter_monotonicity(path)["passed"])
            for field in ["cpu_ns","runnable_delay_ns","count","compute_cpu_ns"]:
                changed = [dict(row) for row in rows]
                changed[-1][field] = changed[2][field]-1
                write_csv(path,fields,changed)
                result = counter_monotonicity(path)
                self.assertFalse(result["passed"])
                self.assertEqual(result["regressions"][0]["field"],field)
                self.assertEqual(result["regressions"][0]["decrease"],1)
            restarted = [{**row,"run_id":10,"time_ns":row["time_ns"]+300,
                          "cpu_ns":1,"runnable_delay_ns":1,"count":1,"compute_cpu_ns":1} for row in rows]
            write_csv(path,fields,rows+restarted)
            self.assertTrue(counter_monotonicity(path)["passed"])

    def test_cold_start_allows_pre_ready_observation_but_requires_reset_before_healthy(self):
        def row(reason,weight=1000):
            return {"health":reason,"weight_a":str(weight),"weight_b":"1000","weight_c":"1000"}
        self.assertTrue(cold_start_verified([row("observation_unhealthy"),row("generation_reset"),row("cold_start"),row("healthy",1200)]))
        self.assertFalse(cold_start_verified([row("observation_unhealthy"),row("healthy",1200)]))
        self.assertFalse(cold_start_verified([row("healthy",1200),row("generation_reset")]))
        self.assertFalse(cold_start_verified([row("observation_unhealthy",1200),row("generation_reset")]))

    def test_cross_process_snapshot_join_detects_queue_age_and_partial_group_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            obs = path/"observations.csv"
            ctl = path/"controller.csv"
            fields = ["time_ns","run_id","healthy","done","stage","queued","held","last_sample_ns","observation_duration_ns"]
            rows = [{"time_ns":100,"run_id":9,"healthy":1,"done":0,"stage":stage,"queued":stage,"held":1,"last_sample_ns":80 if stage else 0,"observation_duration_ns":3} for stage in range(3)]
            control = {"time_ns":200,"run_id":9,"observed_mono_ns":100,"health":"healthy"}
            for stage,label in enumerate("abc"):
                control.update({f"queued_{label}":stage,f"held_{label}":1,f"sample_age_{label}_ms":"0.000120" if stage else "NaN"})
            write_csv(obs,fields,rows)
            write_csv(ctl,list(control),[control,control])
            result = snapshot_coherence(obs,[ctl])
            self.assertTrue(result["passed"])
            self.assertEqual(result["controller_rows_compared"],2)
            for key,value in [("queued_b",6),("sample_age_c_ms","0.000130"),("sample_age_a_ms","0")]:
                wrong = {**control,key:value}
                write_csv(ctl,list(control),[wrong])
                self.assertFalse(snapshot_coherence(obs,[ctl])["passed"])
            write_csv(ctl,list(control),[control])
            write_csv(obs,fields,rows[:2])
            self.assertFalse(snapshot_coherence(obs,[ctl])["passed"])

    def test_m3_startup_gate_uses_post_reset_costs_for_each_controller_instance(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            obs, first, restarted = [path/name for name in ('observer.csv','first.csv','restarted.csv')]
            producer = [dict(time_ns=at,run_id=9,healthy=1,done=0,stage=i,queued=0,held=0,last_sample_ns=at,
                             observation_duration_ns=1,count=n,compute_cpu_ns=cpu_a if i==0 else n*1000)
                        for at,n,cpu_a in [(100,1,500),(200,2,600),(300,3,699)] for i in range(3)]
            write_csv(obs,list(producer[0]),producer)
            def controller(at, epoch, health):
                row = dict(time_ns=at,run_id=9,source_pid=2,observed_mono_ns=at,epoch=epoch,health=health)
                for letter in 'abc':
                    row.update({f'queued_{letter}':0,f'held_{letter}':0,f'sample_age_{letter}_ms':0})
                return row
            original = [controller(100,1,'generation_reset'),controller(200,2,'healthy')]
            restart = [controller(200,1,'generation_reset'),controller(300,2,'cold_start')]
            write_csv(first,list(original[0]),original)
            write_csv(restarted,list(restart[0]),restart)
            self.assertTrue(snapshot_coherence(obs,[first,restarted],policy_mode='full')['passed'])
            restart[-1]['health']='healthy'
            write_csv(restarted,list(restart[0]),restart)
            result = snapshot_coherence(obs,[first,restarted],policy_mode='full')
            self.assertFalse(result['passed'])
            self.assertIn('controller_startup_qualification_mismatch',str(result['issues']))

    def test_expiry_checks_reject_late_and_non_equal_fallback(self):
        deadline = 1_000_000_000
        def row(at, weight=1000, reason="observation_expired"):
            return {"time_ns":str(at),"weight_a":str(weight),"weight_b":"1000","weight_c":"1000","health":reason}
        good = [row(deadline-1,500,"healthy"),row(deadline+20_000_000),row(deadline+40_000_000)]
        self.assertTrue(fallback_checks(good,deadline)["fallback_all_due_ticks_equal"])
        self.assertTrue(fallback_checks(good,deadline)["fallback_within_one_nominal_tick"])
        self.assertFalse(fallback_checks([row(deadline+20_000_001)],deadline)["fallback_within_one_nominal_tick"])
        self.assertFalse(fallback_checks([row(deadline+1,500)],deadline)["fallback_all_due_ticks_equal"])
        self.assertFalse(fallback_checks([row(deadline+1,1000,"healthy")],deadline)["fallback_all_due_ticks_equal"])
        self.assertFalse(fallback_checks([],deadline)["fallback_all_due_ticks_equal"])
        self.assertTrue(fallback_checks(good+[row(deadline+100_000_000,500,"healthy")],deadline,deadline+80_000_000)["fallback_all_due_ticks_equal"])

    def test_observation_summary_uses_actual_runnable_and_counter_increments(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"observations.csv"
            fields = ["time_ns","stage","cpu_ns","runnable_delay_ns","os_state","queued","held","worker_state"]
            rows = [{"time_ns":t,"stage":stage,"cpu_ns":index*(stage+1)*10,
                     "runnable_delay_ns":index*7 if stage==1 else 0,
                     "os_state":ord("R") if stage<2 else ord("S"),
                     "queued":2 if stage==2 and index==0 else 0,"held":1,"worker_state":3 if stage==1 else 2}
                    for index,t in enumerate([100,200]) for stage in range(3)]
            write_csv(path,fields,rows)
            result = observation_summary(path,2)
            self.assertEqual(result["worker_cpu_increment_ns"],{"0":10,"1":20,"2":30})
            self.assertEqual(result["runnable_delay_increment_ns"],{"0":0,"1":7,"2":0})
            self.assertTrue(result["runnable_delay_observed"])
            self.assertEqual(result["sampled_queue_full_ns_by_stage"],[0,0,100])
            self.assertEqual(result["snapshots_with_at_least_two_os_runnable_workers"],2)
            self.assertEqual(result["sampled_runnable_competition_ns"],100)
            for row in rows:
                row["runnable_delay_ns"] = 0
                row["os_state"] = ord("S")
            write_csv(path,fields,rows)
            result = observation_summary(path,2)
            self.assertFalse(result["runnable_delay_observed"])
            self.assertEqual(result["snapshots_with_at_least_two_os_runnable_workers"],0)

    def test_durable_arrivals_require_exact_contract_even_on_aborted_run(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            expected = generate(10,rate="2",phase_seconds="2",phases=1)
            write_manifest(path/"manifest.csv",expected,{})
            arrivals = [{**row,"intended_ns":row["offset_ns"]+100} for row in expected]
            for row in arrivals:
                del row["offset_ns"]
            write_csv(path/"arrivals.csv",ARRIVAL_FIELDS,arrivals)
            self.assertTrue(arrivals_match_manifest(path/"manifest.csv",path/"arrivals.csv"))
            arrivals[-1]["id"] = 0
            write_csv(path/"arrivals.csv",ARRIVAL_FIELDS,arrivals)
            self.assertFalse(arrivals_match_manifest(path/"manifest.csv",path/"arrivals.csv"))
            arrivals[-1]["id"] = len(arrivals)-1
            arrivals[-1]["intended_ns"] += 1
            write_csv(path/"arrivals.csv",ARRIVAL_FIELDS,arrivals)
            self.assertFalse(arrivals_match_manifest(path/"manifest.csv",path/"arrivals.csv"))


if __name__ == "__main__":
    unittest.main()
