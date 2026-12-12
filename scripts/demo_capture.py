#!/usr/bin/env python3
"""Run the BackpressureOS scheduler demo and save its terminal output.

Run as the ordinary user after evaluation is quiescent:
  python3 scripts/demo_capture.py --manifest EXISTING.csv --output NEWDIR

Only the finite runner uses ordinary sudo authentication. No input keystrokes,
passwords, fabricated observations, or performance-benefit claims are recorded.
Asciicast v2: https://docs.asciinema.org/manual/asciicast/v2/
"""
import argparse
from collections import defaultdict
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import signal
import subprocess
import sys
import time
import traceback

from workload_manifest import load_manifest


ROOT = Path(__file__).resolve().parent.parent
TITLE = "BackpressureOS | Three workers on one CPU"
APP_STATES = {0:"startup", 1:"input-wait", 2:"compute", 3:"push/wait", 4:"finished", 5:"log-I/O"}


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_json(path, value):
    with Path(path).open("x") as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write("\n")


def safe(value):
    """Only the recorder's own ANSI escapes may affect the terminal."""
    return str(value).encode("unicode_escape").decode("ascii")


def scheduler_state():
    root = Path("/sys/kernel/sched_ext")
    try:
        status = (root/"state").read_text().strip()
        ops = (root/"root/ops").read_text().strip() if (root/"root/ops").exists() else None
        return {"state":status, "ops":ops, "error":None}
    except OSError as error:
        return {"state":None, "ops":None, "error":str(error)}


def csv_snapshot(path):
    """Return complete saved rows; do not invent a value for an incomplete tail."""
    try:
        content = Path(path).read_text()
    except OSError as error:
        return {"headers":[], "rows":[], "partial_tail":False, "error":str(error)}
    partial = bool(content) and not content.endswith("\n")
    if partial:
        content = content.rsplit("\n",1)[0]+"\n" if "\n" in content else ""
    try:
        reader = csv.DictReader(io.StringIO(content), strict=True)
        rows = list(reader)
        malformed = any(None in row or None in row.values() for row in rows)
        return {"headers":reader.fieldnames or [],
                "rows":[row for row in rows if None not in row and None not in row.values()],
                "partial_tail":partial, "error":"malformed saved CSV row" if malformed else None}
    except csv.Error as error:
        return {"headers":[], "rows":[], "partial_tail":partial, "error":str(error)}


def latest_worker_frame(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[(row.get("run_id"),row.get("time_ns"))].append(row)
    for key in reversed(groups):
        group = groups[key]
        if len(group)==3 and {row.get("stage") for row in group}=={"0","1","2"}:
            return sorted(group,key=lambda row:int(row["stage"]))
    return []


def snapshot(run):
    control = csv_snapshot(run/"weights.csv")
    observed = csv_snapshot(run/"requests.observations.csv")
    now = time.monotonic_ns()
    return {"utc":datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "mono_ns":now,
            "scheduler":scheduler_state(), "controller":control["rows"][-1] if control["rows"] else None,
            "workers":latest_worker_frame(observed["rows"]),
            "csv":{"weights":{"headers":control["headers"],"error":control["error"],"partial_tail":control["partial_tail"]},
                   "observations":{"headers":observed["headers"],"error":observed["error"],"partial_tail":observed["partial_tail"]}}}


def age_ms(now, timestamp):
    try:
        value = int(timestamp)
        return f"{(now-value)/1_000_000:.1f}ms" if 0<value<=now else "absent/future"
    except (TypeError,ValueError):
        return "unavailable"


def render(frame, facts, elapsed, process_status, final=None, error=None, width=132):
    controller, workers = frame["controller"], frame["workers"]
    sched = frame["scheduler"]
    lines = [TITLE,
             f"UTC {frame['utc']} elapsed={elapsed:.3f}s | display ~0.5s",
             f"Manifest: {facts.get('name','waiting')}   requests={facts.get('requests','?')}   sha256={facts.get('sha256','?')[:16]}",
             "Metadata: "+facts.get("nominal","no verified nominal-rate metadata"),
             f"full+kernel events | worker CPU1 controller CPU0 capture CPU{facts.get('capture_cpu','unrestricted')}",
             f"System sched_ext sampled now: state={sched['state']} ops={sched['ops']} error={sched['error']}", ""]
    if controller:
        lines += ["Saved requested weights A/B/C="+"/".join(controller.get("weight_"+s,"?") for s in "abc")
                  +f" health={controller.get('health','?')}",
                  f"runID={controller.get('run_id','?')} row age={age_ms(frame['mono_ns'],controller.get('time_ns'))} obs_age_csv={controller.get('observation_age_ms','?')}ms"]
    else:
        lines += ["Controller CSV: waiting for a complete saved row", ""]
    if workers:
        lines.append(f"Latest complete saved worker frame: runID={workers[0].get('run_id','?')} age={age_ms(frame['mono_ns'],workers[0].get('time_ns'))}")
    else:
        lines.append("Worker CSV: waiting for one complete three-stage frame")
    lines.append("stage   q held app          OS    TID policy CPU          cpu_ns   count")
    for stage in range(3):
        if not workers:
            lines.append(f"  {'ABC'[stage]}     waiting")
            continue
        row = workers[stage]
        try:
            app = APP_STATES.get(int(row["worker_state"]),row["worker_state"])
            os_state = chr(int(row["os_state"]))
        except (KeyError,ValueError,OverflowError):
            app, os_state = "invalid", "?"
        lines.append(f"  {'ABC'[stage]} {row.get('queued','?'):>5} {row.get('held','?'):>4} {app:<12} {os_state:>2} {row.get('tid','?'):>7} {row.get('runtime_policy','?'):>6} {row.get('actual_cpu','?'):>3} {row.get('cpu_ns','?'):>15} {row.get('count','?'):>7}")
    lines += ["q=queued jobs; held=owns one job; count=computations, not request completions.",
              "CPU=last core; cpu_ns=execution nanoseconds; OS=sampled R/S/D/etc.",
              "App: input wait, compute, downstream push/wait, finished, completion I/O.",
              "Policy:0=Linux,7=sched_ext. Finished rows can retain cached OS/policy/CPU.",
              "Saved rows can lag execution. Separate display reads are not atomic.",
              f"Finite runner: {process_status}"]
    if final:
        lines += [f"Actual result: runner_pass={final.get('runner_passed')} integration_pass={final.get('integration_passed')} full_gate={final.get('full_integration_verified')}",
                  f"Completion={final.get('completion_status')} cleanup={final.get('runner_cleanup_passed')} runner_exit={final.get('runner_exit_code')}"]
    else:
        lines += ["Completion/cleanup: waiting for final receipts; no result inferred from live weights.", ""]
    if error:
        lines.append("Failure retained: "+str(error))
    return "\x1b[2J\x1b[H"+"\r\n".join(safe(line)[:max(1,width-1)] for line in lines)+"\r\n"


class Cast:
    def __init__(self, path, command, width, height, display=None):
        self.stream = Path(path).open("x", encoding="utf-8")
        self.display = sys.stdout if display is None else display
        self.started_ns = time.monotonic_ns()
        self.frames = 0
        header = {"version":2, "width":width, "height":height, "timestamp":int(time.time()),
                  "command":shlex.join(command), "title":TITLE, "env":{"TERM":"xterm-256color"}}
        self.stream.write(json.dumps(header)+"\n")
        self.stream.flush()

    def emit(self, data):
        elapsed = (time.monotonic_ns()-self.started_ns)/1_000_000_000
        self.stream.write(json.dumps([elapsed,"o",data],allow_nan=False)+"\n")
        self.stream.flush()
        self.display.write(data)
        self.display.flush()
        self.frames += 1

    def close(self):
        self.stream.close()


def stop_owned(child, actions, label):
    if child is None or child.poll() is not None:
        return True
    actions.append({"action":"SIGTERM", "label":label, "pid":child.pid, "mono_ns":time.monotonic_ns()})
    try:
        child.send_signal(signal.SIGTERM)  # sudo forwards this to its owned finite runner
        child.wait(timeout=30)
    except ProcessLookupError:
        try:
            child.wait(timeout=1)
        except subprocess.TimeoutExpired:
            return False
    except subprocess.TimeoutExpired:
        # Killing a privileged supervisor could orphan the scheduler owner.
        # Retain an explicit unresolved cleanup failure instead of claiming success.
        actions.append({"action":"cleanup_not_confirmed_after_30s", "label":label, "pid":child.pid,
                        "mono_ns":time.monotonic_ns()})
        return False
    except OSError as error:
        actions.append({"action":"cleanup_signal_error", "label":label,"pid":child.pid,"error":str(error)})
        return False
    return child.poll() is not None


def prepare_runner():
    # Keep sudo in the terminal session used for authentication. Isolate
    # keyboard signals so capture can forward one stop to its child.
    os.setpgid(0, 0)
    os.sched_setaffinity(0, {0, 1})


def capture(args):
    if os.geteuid()==0:
        raise ValueError("run capture as the ordinary user; only the finite runner uses sudo")
    available = os.sched_getaffinity(0)
    if not {0,1} <= available:
        raise ValueError("CPUs 0 and 1 must be available before capture affinity is narrowed")
    out = args.output.resolve()
    out.mkdir(parents=True,exist_ok=False)
    run = out/"run"
    child = analysis_child = cast = None
    log = analysis_log = frames = None
    actions = []
    interrupted = []
    previous_handlers = {}
    result = {"schema":"bpos-terminal-rehearsal-v1", "passed":False, "error":None,
              "is_zoom_recording":False, "performance_benefit_inferred":False,
              "disclaimer":"The terminal capture documents scheduler operation only.",
              "commands":[], "actions":actions,
              "started_utc":datetime.now(timezone.utc).isoformat(), "original_affinity":sorted(available)}
    facts = {"capture_cpu":4 if 4 in available else "unrestricted"}
    started = time.monotonic()
    size = shutil.get_terminal_size((132,30))
    width, height = max(80,size.columns), max(26,size.lines)
    def on_signal(signum, frame):
        if not interrupted:
            interrupted.append(signum)
    def emit(final=None):
        current = snapshot(run)
        current["elapsed_s"] = time.monotonic()-started
        frames.write(json.dumps(current,allow_nan=False)+"\n")
        frames.flush()
        status = "not started" if child is None else "running" if child.poll() is None else f"exited {child.returncode}"
        cast.emit(render(current,facts,current["elapsed_s"],status,final,result["error"],width))
    def analyze_saved(allow_prior_interrupt=False):
        nonlocal analysis_child, analysis_log
        command = ["/usr/bin/python3",str(ROOT/"scripts/analyze_integration.py"),
                   "--run",str(run),"--output",str(out/"integration.json")]
        result["commands"].append(command)
        analysis_log = (out/"integration-analysis.log").open("x")
        analysis_child = subprocess.Popen(command,cwd=ROOT,stdout=analysis_log,stderr=subprocess.STDOUT,
                                          start_new_session=True)
        actions.append({"action":"spawn", "label":"analysis", "pid":analysis_child.pid,"mono_ns":time.monotonic_ns()})
        deadline = time.monotonic()+60
        while analysis_child.poll() is None:
            if interrupted and not allow_prior_interrupt:
                raise InterruptedError(f"capture received signal {interrupted[0]}")
            if time.monotonic()>deadline:
                raise TimeoutError("saved integration analysis exceeded 60s")
            emit()
            time.sleep(.5)
        integration = json.loads((out/"integration.json").read_text())
        result.update(analysis_exit_code=analysis_child.returncode,integration_passed=integration.get("passed"),
                      full_integration_verified=integration.get("full_integration_verified"),
                      completion_status=integration.get("completion",{}).get("status"))
        return integration
    try:
        if 4 in available:
            os.sched_setaffinity(0,{4})
        for sig in (signal.SIGINT,signal.SIGTERM):
            previous_handlers[sig] = signal.signal(sig,on_signal)
        original = args.manifest.resolve()
        data = original.read_bytes()
        manifest = out/"manifest.csv"
        with manifest.open("xb") as stream:
            stream.write(data)
        rows = load_manifest(manifest)
        manifest_hash = digest(manifest)
        facts.update(name=original.name,requests=len(rows),sha256=manifest_hash)
        metadata = original.with_suffix(".json")
        if metadata.exists():
            raw = metadata.read_bytes()
            meta = json.loads(raw)
            if meta.get("sha256")!=manifest_hash:
                raise ValueError("manifest metadata hash does not match the preserved CSV")
            with manifest.with_suffix(".json").open("xb") as stream:
                stream.write(raw)
            config = meta.get("config",{})
            values = [f"{label}={config[key]}" for key,label in (("rate","nominal requests/s"),
                      ("phase_seconds","phase seconds"),("ops_per_ms","operations/nominal ms")) if key in config]
            facts["nominal"] = "; ".join(values) if values else "matching metadata contains no nominal-rate fields"
        command = ["/usr/bin/sudo","-n","/usr/bin/python3",str(ROOT/"scripts/run_pipeline.py"),
                   "--manifest",str(manifest),"--output",str(run),"--mode","full","--diagnostics",
                   "--worker-cpu","1","--control-cpu","0","--timeout",str(args.timeout)]
        result.update(manifest_sha256=manifest_hash,manifest_original=str(original),facts=facts,
                      source_sha256={name:digest(ROOT/name) for name in
                                     ("scripts/demo_capture.py","scripts/run_pipeline.py","scripts/analyze_integration.py")})
        result["commands"].append(command)
        write_json(out/"provenance.json",{**result,"asciicast_spec":"https://docs.asciinema.org/manual/asciicast/v2/"})
        write_json(out/"legend.json",{
            "controller_source":"run/weights.csv", "worker_source":"run/requests.observations.csv",
            "weights":"Requested policy preferences in weight_a/b/c; live screen does not prove consumed weights or achieved CPU shares.",
            "q":"queued: bounded queue occupancy", "held":"held: worker owns one request (0/1)",
            "app":"worker_state: application code path; not authoritative runnable status", "app_states":APP_STATES,
            "OS":"os_state: sampled /proc task state encoded as an ASCII integer",
            "TID":"tid: recorded worker thread identity", "policy":"runtime_policy: sampled /proc scheduler policy; 0 ordinary Linux,7 sched_ext",
            "CPU":"actual_cpu: last executed processor, not proof of currently running",
            "cpu_ns":"cumulative schedstat execution time in nanoseconds", "count":"completed computation samples, not final request completions",
            "freshness":"Display shows saved row age and controller-recorded observation age; finished worker fields can be cached.",
            "display":"Approximately0.5s refresh; source observation cadence is a separate measurement. No intermediate frames synthesized."})
        cast = Cast(out/"recording.cast",command,width,height)
        frames = (out/"frames.jsonl").open("x")
        cast.emit("\x1b[?25l")
        emit()
        log = (out/"runner.log").open("x")
        child = subprocess.Popen(command,cwd=ROOT,stdin=subprocess.DEVNULL,stdout=log,
                                 stderr=subprocess.STDOUT,preexec_fn=prepare_runner)
        actions.append({"action":"spawn", "label":"runner", "pid":child.pid, "mono_ns":time.monotonic_ns()})
        deadline = time.monotonic()+args.timeout+60
        while child.poll() is None:
            if interrupted:
                raise InterruptedError(f"capture received signal {interrupted[0]}")
            if time.monotonic()>deadline:
                raise TimeoutError("finite runner exceeded timeout plus 60s startup/cleanup allowance")
            emit()
            time.sleep(.5)
        emit()
        result["runner_exit_code"] = child.returncode
        if child.returncode and not (run/"verification.json").exists():
            raise RuntimeError(f"runner exited {child.returncode} before writing a receipt. See runner.log.")
        receipt = json.loads((run/"verification.json").read_text())
        result.update(runner_passed=receipt.get("passed"),runner_cleanup_passed=receipt.get("cleanup_passed"))
        integration = analyze_saved()
        unchanged = all(digest(ROOT/name)==value for name,value in result["source_sha256"].items())
        result["sources_unchanged"] = unchanged
        result["passed"] = (child.returncode==0 and analysis_child.returncode==0
                            and receipt.get("passed") is True and receipt.get("cleanup_passed") is True
                            and receipt.get("manifest_sha256")==manifest_hash
                            and integration.get("full_integration_verified") is True and unchanged)
        if not result["passed"]:
            result["error"] = "runner or integration gate did not pass; raw failures retained"
    except BaseException as error:
        result["error"] = f"{type(error).__name__}: {error}"
        (out/"failure.txt").write_text(traceback.format_exc())
    finally:
        analysis_stopped = stop_owned(analysis_child,actions,"analysis")
        runner_stopped = stop_owned(child,actions,"runner")
        # Once the interrupted finite runner has finalized its raw files, retain
        # an actual failed integration analysis as well. It cannot turn an abort
        # into a successful rehearsal. No privileged workload is restarted.
        if runner_stopped and analysis_child is None and (run/"verification.json").exists():
            try:
                analyze_saved(allow_prior_interrupt=True)
            except BaseException as error:
                result["post_cleanup_analysis_error"] = str(error)
            analysis_stopped = stop_owned(analysis_child,actions,"analysis")
        result.update(owned_children_stopped=analysis_stopped and runner_stopped,
                      runner_exit_code=child.returncode if child else None,
                      analysis_exit_code=analysis_child.returncode if analysis_child else None,
                      scheduler_after=scheduler_state(),ended_utc=datetime.now(timezone.utc).isoformat(),
                      elapsed_s=time.monotonic()-started)
        result["passed"] = result["passed"] and result["owned_children_stopped"] and not interrupted
        # Interrupted runs may write their final cleanup receipt during SIGTERM handling.
        try:
            receipt = json.loads((run/"verification.json").read_text())
            result.update(runner_passed=receipt.get("passed"),runner_cleanup_passed=receipt.get("cleanup_passed"))
            analysis = json.loads((run/"analysis.json").read_text())
            result["completion_status"] = analysis.get("status")
        except (OSError,ValueError):
            pass
        if cast is not None and frames is not None:
            try:
                emit(result)
                cast.emit("\x1b[?25h")
            except (OSError,ValueError) as error:
                result["display_finalization_error"] = str(error)
                result["passed"] = False
        for stream in (log,analysis_log,frames):
            if stream is not None:
                stream.close()
        if cast is not None:
            cast.close()
            result["cast_events"] = cast.frames
        result["artifact_sha256"] = {name:digest(out/name) for name in
                                      ("recording.cast","frames.jsonl","runner.log","integration.json") if (out/name).is_file()}
        write_json(out/"verification.json",result)
        for sig,previous in previous_handlers.items():
            signal.signal(sig,previous)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest",type=Path,required=True)
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--timeout",type=int,default=90)
    args = parser.parse_args()
    if not 1<=args.timeout<=600:
        parser.error("timeout must be 1..600 seconds")
    try:
        result = capture(args)
    except (OSError,ValueError) as error:
        parser.exit(2,f"demo_capture: {error}\n")
    if sys.stdout.isatty():
        if result["passed"]:
            print("Demo passed.")
        else:
            print("Demo failed.", safe(result["error"] or f"See {args.output}/verification.json"))
    else:
        print(json.dumps({"passed":result["passed"], "output":str(args.output), "error":result["error"]}), flush=True)
    return 0 if result["passed"] else 1


if __name__=="__main__":
    sys.exit(main())
