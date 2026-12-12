#!/usr/bin/env python3
"""Unprivileged, finite M3 replay/health validation with owned-resource cleanup.

Build both Rust binaries first. This runner never invokes sudo, changes kernel
settings, enrolls sched_ext workers, or builds binaries. It refuses an active
sched_ext scheduler and existing output directories. It signals only its own
Popen children and removes only the unique telemetry inode it observed creating.

Examples:
  python3 scripts/validate_pipeline.py --suite correctness --output results/m3/NEW
  python3 scripts/validate_pipeline.py --suite pilot --output results/m3/PILOT \
      --ops-per-ms 400000 --quiet-rate 40 --contended-rate 105 --queue-rate 160

Correctness cases use a dry controller. Expected process-death cases retain
incomplete workload analyses; a passing fault test does not turn that workload
into a successfully drained performance result. Pilot rates are proposals;
measured runnable competition, queue buildup and schedstat increments determine
whether the selected regimes satisfy the gate.
"""
import argparse
from collections import defaultdict
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import signal
import stat
import subprocess
import sys
import tarfile
import time
import traceback
import uuid

from analyze_integration import controller_tick_gaps, mismatched_snapshot_inputs, startup_qualification_issues
from analyze_pipeline import ARRIVAL_FIELDS, analyze
from weight_step import validation_lock
from workload_manifest import MAX_OPS_PER_MS, generate, write_manifest, load_manifest, read_integer_csv

ROOT = Path(__file__).resolve().parent.parent
BENCHMARK = ROOT / "target/release/bpos-benchmark"
CONTROLLER = ROOT / "target/release/bpos-controller"
CORRECTNESS = ["replay_a", "replay_b", "idle", "blocked", "observer_freeze",
               "source_stop", "source_kill", "controller_restart", "source_restart"]
PILOT = ["quiet", "contended", "queue_building"]
TTL_NS = 250_000_000
INTERVAL_NS = 20_000_000


def save(path, value):
    path.write_text(json.dumps(value, indent=2, allow_nan=False) + "\n")


def scheduler_state():
    path = Path("/sys/kernel/sched_ext/state")
    return path.read_text().strip() if path.exists() else "unavailable"


def csv_rows(path):
    """Read only complete rows while a child is appending; raw files stay intact."""
    if not path.exists():
        return []
    text = path.read_text()
    if not text.endswith("\n"):
        text = text.rsplit("\n", 1)[0] + "\n" if "\n" in text else ""
    return [r for r in csv.DictReader(io.StringIO(text)) if None not in r and None not in r.values()]


def weights(row):
    return [int(row[f"weight_{s}"]) for s in "abc"]


def health(row):
    return row.get("health", row.get("health_reason", "missing_health_field"))


def arrivals_match_manifest(manifest_path, arrivals_path):
    """Verify durable intended input independently of a partial completion tail."""
    try:
        expected = load_manifest(manifest_path)
        arrivals = read_integer_csv(arrivals_path, ARRIVAL_FIELDS)
        if len(arrivals) != len(expected):
            return False
        origin = arrivals[0]["intended_ns"] - expected[0]["offset_ns"]
        return origin >= 0 and all(
            all(arrival[key] == request[key] for key in ("id", "phase", "iterations_a", "iterations_b", "iterations_c"))
            and arrival["intended_ns"] == origin + request["offset_ns"]
            for arrival, request in zip(arrivals, expected))
    except (OSError, ValueError, csv.Error):
        return False


def cold_start_verified(rows):
    """Pre-ready unhealthy observations may precede the explicit policy reset."""
    reset = next((i for i,r in enumerate(rows) if health(r)=="generation_reset"),None)
    return reset is not None and all(weights(r)==[1000]*3 and health(r)!="healthy" for r in rows[:reset+1])


def snapshot_coherence(observation_path, controller_paths, policy_mode=None):
    """Join exact immutable producer snapshots to cross-process controller reads.

    This checks logged fields only. In particular, producer logs do not contain
    snapshot.completed, so stage-C count is never substituted for that field.
    Partial producer groups or truncated rows are explicit failures, including
    after an abort; aborted-run failures are retained as unavailable evidence.
    """
    issues = []
    groups = defaultdict(list)
    compared = initial = other = 0
    def read(path):
        content = path.read_text()
        if not content.endswith("\n"):
            issues.append(f"{path.name}: truncated final row")
        rows = list(csv.DictReader(io.StringIO(content)))
        if any(None in r or None in r.values() for r in rows):
            issues.append(f"{path.name}: malformed row")
        return [r for r in rows if None not in r and None not in r.values()]
    try:
        for row in read(observation_path):
            groups[(int(row["run_id"]),int(row["time_ns"]))].append(row)
        run_ids = {key[0] for key in groups}
        snapshots = {}
        for key,rows in groups.items():
            if len(rows)!=3 or {int(r["stage"]) for r in rows}!={0,1,2}:
                issues.append(f"{key}: incomplete or duplicate producer stage group")
                continue
            if any(len({r[field] for r in rows})!=1 for field in ("healthy","done","observation_duration_ns")):
                issues.append(f"{key}: inconsistent producer snapshot fields")
            snapshots[key] = sorted(rows,key=lambda r:int(r["stage"]))
        for path in controller_paths:
            controls = read(path)
            if policy_mode is not None:
                matching = [r for r in controls if int(r["run_id"]) in run_ids]
                for issue in startup_qualification_issues(matching, snapshots, policy_mode):
                    issues.append(f"{path.name}: {issue}")
            for row in controls:
                key = (int(row["run_id"]),int(row["observed_mono_ns"]))
                if key[0]==0 or key[1]==0:
                    initial += 1
                    continue
                if key[0] not in run_ids:
                    other += 1
                    continue
                if key not in snapshots:
                    issues.append(f"{key}: controller observation missing complete producer group")
                    continue
                stages = snapshots[key]
                compared += 1
                for stage,source in enumerate(stages):
                    for field in mismatched_snapshot_inputs(row,stage,source):
                        issues.append(f"{key}: {field} differs across processes")
                if health(row)=="healthy" and any(r["healthy"]!="1" for r in stages):
                    issues.append(f"{key}: controller marked producer-unhealthy observation healthy")
                if health(row)=="terminal" and any(r["done"]!="1" for r in stages):
                    issues.append(f"{key}: controller terminal observation lacks producer done")
    except (OSError, ValueError, KeyError, csv.Error) as exc:
        issues.append(f"invalid snapshot input: {exc}")
    return {"passed":bool(groups) and compared>0 and not issues,"producer_groups":len(groups),
            "controller_rows_compared":compared,"initial_zero_identity_or_timestamp_rows_exempt":initial,
            "other_generation_rows_not_compared":other,"issue_count":len(issues),"issues":issues[:20],
            "age_rounding_tolerance_ns":2,"coverage":"run identity, observed time, producer consistency, queues, held jobs, cost sample ages and healthy/terminal status; completed not logged by producer"}


def capture_source(out):
    files = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT, text=True).splitlines()
    files = sorted(set(f for f in files if not f.startswith(("results/", "output/")) and (ROOT/f).is_file()))
    save(out/"source-sha256.json", {f: hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in files})
    with tarfile.open(out/"source.tar.gz", "w:gz") as archive:
        for f in files:
            archive.add(ROOT/f, arcname=f, recursive=False)
    (out/"source.diff").write_bytes(subprocess.check_output(["git", "diff", "--binary", "HEAD"], cwd=ROOT))
    binaries = {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in [BENCHMARK, CONTROLLER]}
    save(out/"binary-sha256.json", binaries)
    schedstats = Path("/proc/sys/kernel/sched_schedstats")
    save(out/"environment.json", {
        "revision": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip(),
        "uname": list(os.uname()), "uid": os.getuid(), "allowed_cpus": sorted(os.sched_getaffinity(0)),
        "started_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "argv": sys.argv, "scheduler_state": scheduler_state(),
        "sched_schedstats": schedstats.read_text().strip() if schedstats.exists() else None,
        "process_names": subprocess.check_output(["ps", "-eo", "pid,ppid,stat,pcpu,comm"], text=True),
        "note": "No kernel settings changed. schedstat run_delay availability is checked from actual counter increments, not inferred solely from sched_schedstats."})
    return binaries


class Case:
    def __init__(self, out, args, manifest, capacity):
        self.out, self.args, self.manifest, self.capacity = out, args, manifest, capacity
        out.mkdir()
        self.telemetry = Path("/dev/shm")/f"bpos-m3-{os.getpid()}-{uuid.uuid4().hex}"
        if self.telemetry.exists():
            raise RuntimeError("unexpected telemetry collision")
        self.inode = None
        self.children = []
        self.actions = []
        self.benchmarks = []
        self.controllers = []
        self.report = {"passed": False, "error": None, "checks": {}, "actions": self.actions,
                       "telemetry": str(self.telemetry), "capacity": capacity, "commands": []}

    def event(self, kind, **data):
        record = {"kind": kind, "mono_ns": time.monotonic_ns(), **data}
        self.actions.append(record)
        with (self.out/"actions.jsonl").open("a") as stream:
            stream.write(json.dumps(record) + "\n")
        return record["mono_ns"]

    def inspect_inode(self):
        if not self.telemetry.exists():
            return
        info = self.telemetry.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise RuntimeError("unexpected telemetry type/owner; leaving it untouched")
        identity = [info.st_dev, info.st_ino]
        if self.inode is None:
            self.inode = identity
            self.event("telemetry_created", inode=identity)
        elif self.inode != identity:
            raise RuntimeError("telemetry replaced outside the planned restart")

    def spawn(self, label, command, allowed=(0,)):
        log = (self.out/f"{label}.log").open("x")
        try:
            process = subprocess.Popen(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
        except BaseException:
            log.close()
            raise
        child = {"label": label, "process": process, "log": log, "allowed": list(allowed), "forced": False}
        self.children.append(child)
        self.report["commands"].append({"label":label,"argv":command,"pid":process.pid})
        self.event("spawn", label=label, pid=process.pid)
        return child

    def benchmark(self, label="benchmark", freeze_ms=None):
        path = self.out/f"{label}.csv"
        command = [str(BENCHMARK), "--manifest", str(self.manifest), "--csv", str(path),
                   "--telemetry", str(self.telemetry), "--worker-cpus", str(self.args.worker_cpu),
                   "--generator-cpu", str(self.args.control_cpu), "--capacity", str(self.capacity), "--delay-ms", "500"]
        if freeze_ms is not None:
            command += ["--observer-freeze-after-ms", str(freeze_ms)]
        else:
            command += ["--require-controller"]
        child = self.spawn(label,command)
        child["csv"] = path
        self.benchmarks.append(child)
        self.wait(lambda:self.telemetry.exists(),3,"telemetry creation",watch=child)
        self.inspect_inode()
        return child

    def controller(self, label="controller"):
        path = self.out/f"{label}.csv"
        command = [str(CONTROLLER), "--telemetry", str(self.telemetry), "--csv", str(path),
                   "--backend", "dry", "--mode", "full", "--control-cpu", str(self.args.control_cpu),
                   "--interval-ms", "20", "--observation-ttl-ms", "250",
                   "--max-seconds", str(int(self.args.timeout_seconds)+10)]
        child = self.spawn(label,command)
        child["csv"] = path
        self.controllers.append(child)
        return child

    def wait(self, condition, seconds, description, watch=None):
        deadline = time.monotonic()+seconds
        while True:
            value = condition()
            if value:
                return value
            self.inspect_inode()
            if watch and watch["process"].poll() is not None:
                raise RuntimeError(f'{description}: {watch["label"]} exited {watch["process"].returncode}')
            if time.monotonic() >= deadline:
                raise TimeoutError(description)
            time.sleep(.01)

    def learned(self, controller):
        return self.wait(lambda:next((r for r in reversed(csv_rows(controller["csv"]))
                                     if health(r)=="healthy" and weights(r)!=[1000]*3),None),
                         6,"controller learned unequal weights",watch=controller)

    def signal(self, child, sig, allowed=None):
        if child["process"].poll() is not None:
            raise RuntimeError(f'{child["label"]} already exited before signal')
        if allowed is not None:
            child["allowed"] = list(allowed)
        when = self.event("signal",label=child["label"],pid=child["process"].pid,signal=int(sig))
        child["process"].send_signal(sig)
        return when

    def wait_exit(self, child, seconds=None):
        self.wait(lambda:child["process"].poll() is not None,
                  seconds or self.args.timeout_seconds,f'{child["label"]} finite exit')
        return child["process"].returncode

    def remove_owned_telemetry(self):
        if not self.telemetry.exists():
            self.inode = None
            return
        info = self.telemetry.lstat()
        if self.inode != [info.st_dev,info.st_ino] or not stat.S_ISREG(info.st_mode):
            raise RuntimeError("refusing to remove a telemetry inode not owned by this case")
        self.telemetry.unlink()
        self.event("telemetry_unlinked", inode=self.inode)
        self.inode = None

    def cleanup(self):
        problems = []
        for child in reversed(self.children):
            process = child["process"]
            if process.poll() is None:
                try:
                    process.send_signal(signal.SIGCONT)
                    process.send_signal(signal.SIGTERM)
                    if child not in self.controllers:
                        child["allowed"].append(-signal.SIGTERM)
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    child["forced"] = True
                    process.kill()
                    process.wait(timeout=3)
                except ProcessLookupError:
                    process.wait(timeout=3)
            child["log"].close()
            if process.returncode not in child["allowed"]:
                problems.append(f'{child["label"]}: exit {process.returncode}, expected {child["allowed"]}')
            if child["forced"]:
                problems.append(f'{child["label"]}: forced cleanup kill')
        try:
            self.remove_owned_telemetry()
        except Exception as exc:
            problems.append(str(exc))
        self.report["children"] = [{"label":c["label"],"pid":c["process"].pid,
                                     "exit_code":c["process"].returncode,"expected_exit_codes":c["allowed"],
                                     "forced_kill":c["forced"]} for c in self.children]
        self.report["cleanup_errors"] = problems
        self.report["cleanup_passed"] = not problems and all(c["process"].poll() is not None for c in self.children) and not self.telemetry.exists()


def observation_summary(path, capacity):
    rows = csv_rows(path)
    groups = defaultdict(list)
    for row in rows:
        groups[int(row["time_ns"])].append(row)
    complete = [(t,rs) for t,rs in sorted(groups.items()) if len(rs)==3 and {int(r["stage"]) for r in rs}=={0,1,2}]
    cpu = {}
    delay = {}
    for stage in range(3):
        selected = [r for _,rs in complete for r in rs if int(r["stage"])==stage]
        cpu[str(stage)] = max((int(r["cpu_ns"]) for r in selected),default=0)-min((int(r["cpu_ns"]) for r in selected),default=0)
        delay[str(stage)] = max((int(r["runnable_delay_ns"]) for r in selected),default=0)-min((int(r["runnable_delay_ns"]) for r in selected),default=0)
    runnable_competition = 0
    queue_full_samples = 0
    blocked_samples = 0
    healthy_blocked_samples = 0
    queue_full_ns = [0]*3
    competition_ns = 0
    for index,(timestamp,rs) in enumerate(complete):
        rs = sorted(rs,key=lambda r:int(r["stage"]))
        span = complete[index+1][0]-timestamp if index+1<len(complete) else 0
        competing = sum(int(r["os_state"])==ord('R') for r in rs)>=2
        runnable_competition += competing
        competition_ns += span if competing else 0
        full = [int(r["queued"])==capacity for r in rs]
        queue_full_samples += any(full)
        blocked = any(int(r["worker_state"])==3 for r in rs)
        blocked_samples += blocked
        healthy_blocked_samples += blocked and all(r.get("healthy")=="1" for r in rs)
        for stage in range(3):
            queue_full_ns[stage] += span if full[stage] else 0
    duration = complete[-1][0]-complete[0][0] if len(complete)>1 else 0
    return {"snapshot_count":len(complete),"observed_span_ns":duration,
            "snapshots_with_at_least_two_os_runnable_workers":runnable_competition,
            "sampled_runnable_competition_ns":competition_ns,
            "queue_full_snapshots":queue_full_samples,"blocked_output_snapshots":blocked_samples,
            "healthy_blocked_output_snapshots":healthy_blocked_samples,
            "sampled_queue_full_ns_by_stage":queue_full_ns,"worker_cpu_increment_ns":cpu,
            "max_queued_by_stage":[max((int(r["queued"]) for _,rs in complete for r in rs if int(r["stage"])==stage),default=0) for stage in range(3)],
            "max_held_by_stage":[max((int(r["held"]) for _,rs in complete for r in rs if int(r["stage"])==stage),default=0) for stage in range(3)],
            "runnable_delay_increment_ns":delay,
            "runnable_delay_observed":any(v>0 for v in delay.values()),
            "note":"Queue/runnable dwell estimates hold each sampled state until the next snapshot; they are sampled diagnostics, not exact scheduler event intervals."}


def counter_monotonicity(path):
    """Reject every cumulative-counter decrease within a source generation/stage."""
    fields = ("cpu_ns", "runnable_delay_ns", "count", "compute_cpu_ns")
    previous = {}
    regressions = []
    comparisons = 0
    rows = csv_rows(path)
    for row in rows:
        key = (int(row["run_id"]), int(row["stage"]))
        timestamp = int(row["time_ns"])
        if key in previous:
            old = previous[key]
            for field in fields:
                comparisons += 1
                before, current = int(old[field]), int(row[field])
                if current < before:
                    regressions.append({"run_id": key[0], "stage": key[1], "field": field,
                                        "previous_time_ns": int(old["time_ns"]), "time_ns": timestamp,
                                        "previous_value": before, "value": current,
                                        "decrease": before-current})
        previous[key] = row
    return {"passed":bool(rows) and comparisons>0 and not regressions,
            "observation_rows":len(rows), "field_comparisons":comparisons,
            "generation_stage_pairs":len(previous), "regression_count":len(regressions),
            "regressions":regressions[:50], "fields_checked":list(fields),
            "scope":"Exact integer comparison of consecutive recorded observations per run_id/stage; no clamping or tolerance. New generations may reset counters. Snapshot completeness is a separate gate."}


def fallback_checks(rows, deadline, until=None):
    selected = [r for r in rows if int(r["time_ns"])>deadline and (until is None or int(r["time_ns"])<until)]
    equal = bool(selected) and all(weights(r)==[1000]*3 and health(r)!="healthy" for r in selected)
    first = int(selected[0]["time_ns"]) if selected else None
    return {"fallback_all_due_ticks_equal":equal,
            "fallback_within_one_nominal_tick":first is not None and first-deadline<=INTERVAL_NS,
            "fallback_first_tick_lateness_ns":first-deadline if first else None,
            "fallback_due_tick_count":len(selected)}


def source_fallback_checks(rows, fault_ns, until=None):
    """Early lifetime-detected fallback counts; stale due output never does."""
    selected = [r for r in rows if int(r["time_ns"])>=fault_ns
                and (until is None or int(r["time_ns"])<until)]
    due = [r for r in selected if int(r["time_ns"])>=fault_ns+TTL_NS]
    first = next((int(r["time_ns"]) for r in selected
                  if weights(r)==[1000]*3 and health(r)!="healthy"),None)
    return {"fallback_all_due_ticks_equal":bool(due) and all(weights(r)==[1000]*3 and health(r)!="healthy" for r in due),
            "fallback_within_ttl_plus_one_nominal_tick":first is not None and first<=fault_ns+TTL_NS+INTERVAL_NS,
            "fallback_first_response_ns":first-fault_ns if first is not None else None,
            "fallback_bound_ns":TTL_NS+INTERVAL_NS,"fallback_due_tick_count":len(due)}


def run_case(out,args,name,manifest,capacity):
    case = Case(out,args,manifest,capacity)
    checks = case.report["checks"]
    special = {}
    try:
        controller = case.controller()
        benchmark = case.benchmark(freeze_ms=1200 if name=="observer_freeze" else None)
        learned = case.learned(controller)
        special["learned_row_time_ns"] = int(learned["time_ns"])
        case.event("learned_unequal", row_time_ns=int(learned["time_ns"]), weights=weights(learned))
        if name=="source_stop":
            at = case.signal(benchmark,signal.SIGSTOP)
            case.wait(lambda:len([r for r in csv_rows(controller["csv"]) if int(r["time_ns"])>at+500_000_000])>0,2,"controller continues during source stop",watch=controller)
            resumed = case.signal(benchmark,signal.SIGCONT)
            special.update(stop_ns=at,resume_ns=resumed)
        elif name in ("source_kill","source_restart"):
            old = case.learned(controller)
            old_run = int(old["run_id"])
            old_inode = list(case.inode)
            held_fd = os.open(case.telemetry,os.O_RDONLY) if name=="source_restart" else None
            try:
                at = case.signal(benchmark,signal.SIGKILL,allowed=(-signal.SIGKILL,))
                case.wait_exit(benchmark,3)
                case.wait(lambda:len([r for r in csv_rows(controller["csv"]) if int(r["time_ns"])>at+500_000_000])>0,2,"controller continues after source death",watch=controller)
                special.update(kill_ns=at,old_run_id=old_run)
                if name=="source_restart":
                    case.remove_owned_telemetry()
                    restarted = case.event("source_restart_begin")
                    benchmark = case.benchmark("benchmark-restarted")
                    special.update(restart_ns=restarted,new_inode=list(case.inode),old_inode=old_inode)
                    new = case.learned(controller)
                    # learned() may find an old row; explicitly wait for new generation.
                    new = case.wait(lambda:next((r for r in reversed(csv_rows(controller["csv"])) if health(r)=="healthy" and int(r["run_id"]) not in (0,old_run) and weights(r)!=[1000]*3),None),6,"new source generation learned",watch=controller)
                    special["new_run_id"] = int(new["run_id"])
            finally:
                if held_fd is not None:
                    os.close(held_fd)
        elif name=="controller_restart":
            case.signal(controller,signal.SIGTERM)
            case.wait_exit(controller,3)
            controller = case.controller("controller-restarted")
            case.learned(controller)
        if name!="source_kill":
            case.wait_exit(benchmark)
        if name in ("source_kill","observer_freeze"):
            # A dead/frozen source has no healthy terminal observation. Stop the
            # still-running controller after retaining several fallback ticks.
            at = case.event("controller_final_observation_wait")
            case.wait(lambda:any(int(r["time_ns"])>at+350_000_000 for r in csv_rows(controller["csv"])),2,"post-source fallback capture",watch=controller)
            case.signal(controller,signal.SIGTERM)
        case.wait_exit(controller,3)
        checks["completed_planned_actions"] = True
    except BaseException as exc:
        case.report["error"] = f"{type(exc).__name__}: {exc}"
        (out/"failure.txt").write_text(traceback.format_exc())
    finally:
        case.cleanup()
    try:
        all_control = []
        for child in case.controllers:
            rows = csv_rows(child["csv"])
            all_control.extend(rows)
            special[child["label"]+"_cadence"] = {
                "maximum_recorded_tick_gap_ns":max(controller_tick_gaps(rows),default=None),
                "nominal_interval_ns":INTERVAL_NS,
                "interpretation":"Measured VM scheduling/call/I/O cadence; no hard 20ms scheduling guarantee."}
            checks[child["label"]+"_produced_rows"] = bool(rows)
            checks[child["label"]+"_unhealthy_is_equal"] = all(health(r)=="healthy" or weights(r)==[1000]*3 for r in rows)
            checks[child["label"]+"_backend_ok"] = bool(rows) and all(r.get("backend_ok")=="1" for r in rows)
            if child["label"]=="controller-restarted":
                live = [r for r in rows if int(r["run_id"])!=0]
                checks["controller_restart_cold_start"] = cold_start_verified(live)
        checks["learned_unequal_before_fault"] = any(health(r)=="healthy" and weights(r)!=[1000]*3 for r in all_control)
        for index,child in enumerate(case.benchmarks):
            csv_path = child["csv"]
            result = analyze(manifest,csv_path.with_suffix(".arrivals.csv"),csv_path.with_suffix(".completions.csv"),
                             require_admissions=True, require_completion_evidence=True)
            save(out/f'{child["label"]}-analysis.json',result)
            aborted = child["process"].returncode == -signal.SIGKILL
            if name == "observer_freeze":
                # The deliberate freeze prevents independent observation of the drain.
                expected_trace = ([i["code"] for i in result["issues"]] == ["missing_terminal_completion_observation"]
                                  and result["primary"] is None)
            else:
                expected_trace = result["status"] in ("incomplete","invalid") if aborted else result["status"]=="complete"
            checks[child["label"]+"_trace_expected_status"] = expected_trace
            if aborted:
                checks[child["label"]+"_abort_no_primary"] = result["primary"] is None
                checks[child["label"]+"_all_arrivals_durable"] = arrivals_match_manifest(manifest,csv_path.with_suffix(".arrivals.csv"))
                checks[child["label"]+"_some_completions_durable"] = bool(csv_rows(csv_path.with_suffix(".completions.csv")))
            summary = observation_summary(csv_path.with_suffix(".observations.csv"),capacity)
            save(out/f'{child["label"]}-observations.json',summary)
            coherence = snapshot_coherence(csv_path.with_suffix(".observations.csv"),
                                          [c["csv"] for c in case.controllers], policy_mode="full")
            coherence["aborted_source"] = aborted
            save(out/f'{child["label"]}-snapshot-coherence.json',coherence)
            counters = counter_monotonicity(csv_path.with_suffix(".observations.csv"))
            counters["aborted_source"] = aborted
            save(out/f'{child["label"]}-counter-monotonicity.json',counters)
            if not aborted:
                checks[child["label"]+"_snapshot_coherence"] = coherence["passed"]
                checks[child["label"]+"_counters_monotonic"] = counters["passed"]
            if name in ("blocked","contended","queue_building"):
                checks["runnable_competition_observed"] = summary["snapshots_with_at_least_two_os_runnable_workers"]>0
                checks["all_workers_receive_cpu"] = all(v>0 for v in summary["worker_cpu_increment_ns"].values())
                checks["runnable_delay_observed"] = summary["runnable_delay_observed"]
                if name in ("blocked","queue_building"):
                    checks["queue_buildup_observed"] = summary["queue_full_snapshots"]>0
                    checks["output_blocking_observed"] = summary["blocked_output_snapshots"]>0
                    checks["output_blocking_is_observation_healthy"] = summary["healthy_blocked_output_snapshots"]>0
            if name=="quiet":
                checks["quiet_has_no_full_queue"] = summary["queue_full_snapshots"]==0
        if name=="idle":
            idle = [r for r in all_control if health(r)=="healthy" and all(int(r[f"queued_{s}"])==0 and int(r[f"held_{s}"])==0 for s in "abc") and all(float(r[f"sample_age_{s}_ms"])>250 for s in "abc")]
            checks["fresh_idle_with_old_cost_samples"] = len(idle)>=10
            checks["idle_retains_unequal_preference"] = bool(idle) and all(weights(r)!=[1000]*3 for r in idle)
        if name=="observer_freeze":
            rows = csv_rows(case.controllers[0]["csv"])
            observed = [int(r["observed_mono_ns"]) for r in rows if int(r["observed_mono_ns"])>0]
            deadline = max(observed,default=0)+TTL_NS
            fallback = fallback_checks(rows,deadline)
            special["expiry"] = fallback
            checks["observer_freeze_fallback"] = fallback["fallback_all_due_ticks_equal"]
            checks["observer_freeze_deadline"] = fallback["fallback_within_one_nominal_tick"]
            checks["observer_expiry_reason_observed"] = any(health(r)=="observation_expired" for r in rows)
            checks["unequal_before_observer_froze"] = special.get("learned_row_time_ns",2**64)<deadline-TTL_NS
            completions = csv_rows(case.benchmarks[0]["csv"].with_suffix(".completions.csv"))
            checks["work_continues_after_observer_freeze"] = any(int(r["finished_ns"])>deadline for r in completions)
        if name in ("source_stop","source_kill","source_restart"):
            at = special.get("stop_ns",special.get("kill_ns",0))
            until = special.get("resume_ns",special.get("restart_ns"))
            fallback = source_fallback_checks(csv_rows(case.controllers[0]["csv"]),at,until)
            special["source_fault_fallback"] = fallback
            checks["source_fault_fallback"] = fallback["fallback_all_due_ticks_equal"]
            checks["source_fault_deadline"] = fallback["fallback_within_ttl_plus_one_nominal_tick"]
        if name=="source_stop":
            checks["source_recovers_after_resume"] = any(int(r["time_ns"])>special.get("resume_ns",2**64) and health(r)=="healthy" and weights(r)!=[1000]*3 for r in all_control)
        if name=="source_restart":
            new_id = special.get("new_run_id",-1)
            restarted_rows = [r for r in all_control if int(r["run_id"])==new_id]
            checks["source_restart_new_inode"] = special.get("new_inode")!=special.get("old_inode") and "new_inode" in special
            checks["source_restart_cold_start"] = cold_start_verified(restarted_rows)
            checks["source_restart_new_identity"] = new_id not in (-1,0,special.get("old_run_id"))
        if name not in ("source_kill","observer_freeze"):
            checks["terminal_equal_observed"] = any(health(r)=="terminal" and weights(r)==[1000]*3 for r in all_control)
        case.report["details"] = special
    except Exception as exc:
        case.report["error"] = case.report["error"] or f"analysis: {type(exc).__name__}: {exc}"
        (out/"analysis-failure.txt").write_text(traceback.format_exc())
    case.report["passed"] = case.report["error"] is None and case.report["cleanup_passed"] and bool(checks) and all(checks.values())
    save(out/"verification.json",case.report)
    return case.report


def prepare_manifest(out,args,name):
    path = out/"manifests"/f"{name}.csv"
    if name in ("replay_a","replay_b"):
        path = out/"manifests"/"paired.csv"
        if path.exists():
            return path
    rate,seconds,phases = "60","1.5",3
    if name in ("observer_freeze","source_stop","source_kill","controller_restart","source_restart"):
        seconds,phases = "2",2
    if name=="blocked":
        rate = "180"
    if args.suite=="pilot":
        rate = str({"quiet":args.quiet_rate,"contended":args.contended_rate,"queue_building":args.queue_rate}[name])
        seconds,phases = str(args.phase_seconds),3
    rows = generate(args.ops_per_ms,rate=rate,phase_seconds=seconds,phases=phases)
    if name=="idle":
        rows = generate(args.ops_per_ms,rate="60",phase_seconds="0.4",phases=1)
        rows.append({**rows[-1],"id":len(rows),"offset_ns":3_000_000_000})
    write_manifest(path,rows,{"suite":args.suite,"case":name,"ops_per_ms":args.ops_per_ms,
                              "rate":rate,"phase_seconds":seconds,"phases":phases,
                              "idle_override":name=="idle"})
    return path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--suite",choices=["correctness","pilot"],required=True)
    parser.add_argument("--cases",help="comma-separated diagnostic subset; receipt marks the suite incomplete")
    parser.add_argument("--worker-cpu",type=int,default=1)
    parser.add_argument("--control-cpu",type=int,default=0)
    parser.add_argument("--ops-per-ms",type=int,default=400_000)
    parser.add_argument("--timeout-seconds",type=float,default=40)
    parser.add_argument("--quiet-rate",type=float,default=40)
    parser.add_argument("--contended-rate",type=float,default=105)
    parser.add_argument("--queue-rate",type=float,default=160)
    parser.add_argument("--phase-seconds",type=float,default=5)
    args = parser.parse_args()
    required = CORRECTNESS if args.suite=="correctness" else PILOT
    selected = args.cases.split(',') if args.cases else list(required)
    if not selected or len(set(selected))!=len(selected) or any(name not in required for name in selected):
        parser.error("invalid or duplicate selected case")
    if args.timeout_seconds<5 or args.phase_seconds<1.5 or not 1<=args.ops_per_ms<=MAX_OPS_PER_MS:
        parser.error("invalid timeout, phase duration, or operation count")
    allowed = os.sched_getaffinity(0)
    if args.worker_cpu==args.control_cpu or not {args.worker_cpu,args.control_cpu}<=allowed:
        parser.error("select distinct available worker/control CPUs")
    for binary in [BENCHMARK,CONTROLLER]:
        if not binary.is_file():
            parser.error(f"build first: missing {binary}")
    with validation_lock():
        if scheduler_state() != "disabled":
            parser.error("sched_ext must be disabled for this fair-class validation")
        return run_suite(args, required, selected)


def run_suite(args, required, selected):
    out = args.output.resolve()
    out.mkdir(parents=True,exist_ok=False)
    binaries = capture_source(out)
    save(out/"protocol.json",{"suite":args.suite,"required_cases":required,"selected_cases":selected,
                              "control_interval_ns":INTERVAL_NS,"observation_ttl_ns":TTL_NS,
                              "fallback_gate":"every due tick equal/unhealthy; frozen observer first due tick by last observation+TTL+20ms; source fault first equal/unhealthy response after fault by fault+TTL+20ms (early identity fallback counts)",
                              "config":{k:str(v) if isinstance(v,Path) else v for k,v in vars(args).items()},
                              "runnable_delay_gate":"actual schedstat run_delay increments under contention; no kernel settings modified",
                              "backend":"dry", "limitations":"No BPF publication, nice scheduling, or policy performance claim from these tests."})
    os.sched_setaffinity(0,{args.control_cpu})
    def interrupted(signum,frame):
        raise KeyboardInterrupt(f"signal {signum}")
    signal.signal(signal.SIGTERM,interrupted)
    results = {}
    try:
        for name in selected:
            manifest = prepare_manifest(out,args,name)
            capacity = 1 if name=="blocked" else 8
            report = run_case(out/name,args,name,manifest,capacity)
            results[name] = report
            failures = [key for key,value in report["checks"].items() if not value]
            print(f'{name}: passed={report["passed"]} failed_checks={failures} error={report["error"]}',flush=True)
            if not report["cleanup_passed"] or report["error"] and report["error"].startswith("KeyboardInterrupt"):
                break
    finally:
        unchanged = all(hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==digest for path,digest in binaries.items())
        all_selected = len(results)==len(selected) and all(r["passed"] for r in results.values())
        full_suite = set(results)==set(required)
        paired_manifest = None
        if {"replay_a","replay_b"}<=results.keys():
            try:
                first = json.loads((out/"replay_a/benchmark-analysis.json").read_text())
                second = json.loads((out/"replay_b/benchmark-analysis.json").read_text())
                paired_manifest = (first["status"]==second["status"]=="complete"
                                   and first["input_sha256"]["manifest"]==second["input_sha256"]["manifest"])
            except (OSError, ValueError, KeyError):
                paired_manifest = False
            all_selected = all_selected and paired_manifest
        summary = {"passed":all_selected and unchanged,"all_required_cases_executed":full_suite,
                   "suite_gate_passed":all_selected and unchanged and full_suite,
                   "paired_manifest_identity_verified":paired_manifest,
                   "binary_hashes_unchanged":unchanged,"cases":results,"scheduler_after":scheduler_state()}
        save(out/"verification.json",summary)
    return 0 if summary["passed"] else 1


if __name__=="__main__":
    raise SystemExit(main())
