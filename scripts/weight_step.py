#!/usr/bin/env python3
"""Finite M1/M2 validation. Refuses active schedulers/pins; preserves every run.

sudo python3 scripts/weight_step.py --suite publication --output results/publication/RUN
sudo python3 scripts/weight_step.py --suite steps --output results/weight-step/RUN
"""
import argparse
from contextlib import contextmanager, ExitStack
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tarfile
import time
import traceback

from analyze_weight_step import CPU_BIN_NS, MAX_ENDPOINT_BRACKET_NS, MIN_SOLO_RENEWAL_SHARE, REPETITIONS, SAMPLE_INTERVAL_MS, analyze_trial

ROOT = Path(__file__).resolve().parent.parent
PINS = [Path('/sys/fs/bpf') / name for name in ('bpos_stage_weights', 'bpos_stage_tids')]
SCHEDULER_LOCK = Path('/run/lock/backpressureos-validation.lock')
USERSPACE_LOCK_DIR = Path('/tmp')


@contextmanager
def validation_lock(*, attach=False):
    """Keep the attach lock and the workspace owner's CPU lock through cleanup."""
    owner = ROOT.stat().st_uid
    common = USERSPACE_LOCK_DIR / f'bpos-userspace-validation-{owner}.lock'
    paths = (SCHEDULER_LOCK, common) if attach else (common,)
    flags = os.O_RDWR | os.O_NOFOLLOW
    with ExitStack() as locks:
        for path in paths:
            created = False
            try:
                fd = os.open(path, flags)
            except FileNotFoundError:
                try:
                    fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o600)
                    created = True
                except FileExistsError:
                    fd = os.open(path, flags)
            lock = locks.enter_context(os.fdopen(fd, 'r+b'))
            if created and path == common and os.geteuid() == 0:
                os.fchown(lock.fileno(), owner, -1)
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as error:
                raise BlockingIOError(f'another validation run holds {path}') from error
        yield


def state():
    ops = Path('/sys/kernel/sched_ext/root/ops')
    return {'state': Path('/sys/kernel/sched_ext/state').read_text().strip(),
            'ops': ops.read_text().strip() if ops.exists() else None}


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2) + '\n')


def preflight():
    if state()['state'] != 'disabled':
        raise RuntimeError('existing sched_ext scheduler; leave it untouched')
    if any(p.exists() for p in PINS):
        raise RuntimeError('existing project pins; investigate ownership first')


def capture_source(out):
    files = subprocess.check_output(['git', 'ls-files', '--cached', '--others', '--exclude-standard'], cwd=ROOT, text=True).splitlines()
    files = sorted(set(f for f in files if not f.startswith(('results/', 'output/')) and (ROOT/f).is_file()))
    hashes = {f: hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in files}
    save(out/'source-sha256.json', hashes)
    with tarfile.open(out/'source.tar.gz', 'w:gz') as archive:
        for f in files:
            archive.add(ROOT/f, arcname=f, recursive=False)
    (out/'source.diff').write_bytes(subprocess.check_output(['git', 'diff', '--binary', 'HEAD'], cwd=ROOT))
    binaries = ['target/release/weight-probe', 'crates/bpos-loader/target/release/bpos-loader', 'bpf/build/scx_bpos.bpf.o']
    save(out/'binary-sha256.json', {f: hashlib.sha256((ROOT/f).read_bytes()).hexdigest() for f in binaries})
    metadata = {'revision': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip(),
                'status': subprocess.check_output(['git', 'status', '--short', '--branch'], cwd=ROOT, text=True),
                'uname': list(os.uname()), 'allowed_cpus': sorted(os.sched_getaffinity(0)),
                'started_utc': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime()),
                'commands': [sys.argv], 'state_before': state()}
    for key, cmd in [('rust', ['rustc','--version']), ('clang', ['clang','--version']),
                     ('bpftool', ['bpftool','version']), ('topology', ['lscpu']),
                     ('processes', ['ps','-eo','pid,ppid,stat,pcpu,comm'])]:
        r = subprocess.run(cmd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        metadata[key] = {'argv': cmd, 'exit_code': r.returncode, 'output': r.stdout}
    save(out/'environment.json', metadata)


def stop(proc):
    forced = False
    if proc is not None and proc.poll() is None:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            forced = True
            proc.kill()
            proc.wait(timeout=5)
    return forced


def trial(out, args):
    out.mkdir()
    preflight()
    report = {'passed': False, 'before': state(), 'error': None}
    loader = probe = None
    try:
        with (out/'loader.log').open('w') as loader_log, (out/'probe.log').open('w') as probe_log, (out/'state.jsonl').open('w') as states:
            loader_cmd = [str(ROOT/'crates/bpos-loader/target/release/bpos-loader'),
                          str(ROOT/'bpf/build/scx_bpos.bpf.o'), '--events', str(out/'kernel.csv')]
            probe_cmd = [str(ROOT/'target/release/weight-probe'), '--suite', args.suite,
                         '--output', str(out), '--worker-cpu', str(args.worker_cpu),
                         '--control-cpu', str(args.control_cpu)]
            report['commands'] = [loader_cmd, probe_cmd]
            save(out/'verification.json', report)
            loader = subprocess.Popen(loader_cmd, cwd=ROOT, stdout=loader_log, stderr=subprocess.STDOUT)
            deadline = time.monotonic() + 8
            while state() != {'state':'enabled','ops':'bpos'}:
                if loader.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError('loader did not attach; see loader.log')
                time.sleep(.05)
            for pin in PINS:
                r = subprocess.run(['bpftool','-j','map','show','pinned',str(pin)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, check=True)
                (out/(pin.name+'-info.json')).write_bytes(r.stdout)
            probe = subprocess.Popen(probe_cmd, cwd=ROOT, stdout=probe_log, stderr=subprocess.STDOUT)
            probe_started = time.monotonic()
            deadline = time.monotonic() + 40
            while probe.poll() is None:
                current = state()
                states.write(json.dumps({'mono_ns':time.monotonic_ns(), **current})+'\n')
                states.flush()
                if current != {'state':'enabled','ops':'bpos'} or loader.poll() is not None:
                    raise RuntimeError('scheduler detached during probe')
                if time.monotonic() >= deadline:
                    raise TimeoutError('finite probe exceeded 40-second timeout')
                if args.interrupt_after_ms and (time.monotonic()-probe_started)*1000 >= args.interrupt_after_ms:
                    signal.raise_signal(signal.SIGTERM)
                time.sleep(.1)
            if probe.returncode:
                raise RuntimeError(f'probe exited {probe.returncode}; see probe.log')
            report['during'] = state()
    except BaseException as exc:
        report['error'] = f'{type(exc).__name__}: {exc}'
        (out/'failure.txt').write_text(traceback.format_exc())
    finally:
        report['forced_probe_kill'] = stop(probe)
        report['forced_loader_kill'] = stop(loader)
        report['probe_exit'] = probe.returncode if probe else None
        report['loader_exit'] = loader.returncode if loader else None
        report['after'] = state()
        report['remaining_pins'] = [str(p) for p in PINS if p.exists()]
        report['cleanup_passed'] = report['after']['state'] == 'disabled' and not report['remaining_pins'] and report['loader_exit'] == 0
        save(out/'verification.json', report)
    if report['error'] is None and report['cleanup_passed']:
        try:
            analysis = analyze_trial(out, args.suite, args.worker_cpu, require_cpu_charge=True,
                                     bounded_slices=True, require_renewals=True, require_resume=True)
            save(out/'analysis.json', analysis)
            report['passed'] = analysis['passed']
        except Exception as exc:
            report['error'] = f'analysis: {type(exc).__name__}: {exc}'
            (out/'analysis-failure.txt').write_text(traceback.format_exc())
    save(out/'verification.json', report)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--suite', choices=REPETITIONS, required=True)
    parser.add_argument('--worker-cpu', type=int, default=1)
    parser.add_argument('--control-cpu', type=int, default=0)
    parser.add_argument('--interrupt-after-ms', type=int, default=0,
                        help='inject SIGTERM into the runner; produces an intentionally failed receipt to test cleanup')
    args = parser.parse_args()
    def interrupted(signum, frame):
        raise KeyboardInterrupt(f'signal {signum}')
    signal.signal(signal.SIGTERM, interrupted)
    if os.geteuid() != 0:
        parser.error('root is required for the live scheduler')
    if args.interrupt_after_ms < 0:
        parser.error('interrupt-after-ms must be nonnegative')
    allowed = os.sched_getaffinity(0)
    if args.worker_cpu == args.control_cpu or not {args.worker_cpu, args.control_cpu} <= allowed:
        parser.error('select two distinct available CPUs')
    with validation_lock(attach=True):
        return run_suite(args)


def run_suite(args):
    preflight()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    capture_source(out)
    # Written before any trial. These thresholds are not tuned to observations.
    protocol = {'suite': args.suite, 'repetitions': REPETITIONS[args.suite],
                'phase_seconds': 5, 'settling_exclusion_seconds': 1,
                'share_tolerance_percentage_points': 5, 'sample_interval_ms': SAMPLE_INTERVAL_MS,
                'maximum_endpoint_bracket_ns': MAX_ENDPOINT_BRACKET_NS, 'maximum_interior_sample_gap_ns': CPU_BIN_NS,
                'publication_interval_ms': 20, 'stress_publication_interval_us': 100,
                'publication_expiry_ms': 250, 'worker_cpu': args.worker_cpu,
                'control_cpu': args.control_cpu, 'minimum_settled_cpu_utilization': .80,
                'cpu_capacity_check': 'Summed thread CPU increments must fit one CPU within the measured window and its enclosing sample brackets.',
                'worker_cpu_check': 'Bracket each independent thread-clock read with execution counters from the same worker and check virtual-time continuity on return.',
                'publication_phase_settling_ms': 100, 'require_zero_event_drops': True,
                'require_cpu_charge': True, 'bounded_slices': True, 'require_renewals': True,
                'require_resume_accounting': True,
                'minimum_stress_writes': 1000, 'minimum_stress_reads_per_stage_per_vector': 20,
                'intentional_sigterm_after_ms': args.interrupt_after_ms,
                'require_sampled_workers_runnable': 'Active workers runnable, inactive workers sleeping.',
                'note': 'VM mechanism validation, not a pipeline performance comparison'}
    if args.suite == 'solo':
        protocol['minimum_solo_exhausted_renewal_share'] = MIN_SOLO_RENEWAL_SHARE
    save(out/'protocol.json', protocol)
    os.sched_setaffinity(0, {args.control_cpu})
    results = []
    try:
        for rep in range(1, protocol['repetitions']+1):
            report = trial(out/f'trial-{rep:02}', args)
            results.append(report)
            print(f'{out.name} trial {rep}: passed={report["passed"]} error={report["error"]}', flush=True)
            if not report['cleanup_passed'] or report['error']:
                break
    finally:
        summary = {'passed':len(results)==protocol['repetitions'] and all(r['passed'] for r in results),
                   'trials':results, 'after':state(), 'remaining_pins':[str(p) for p in PINS if p.exists()]}
        save(out/'verification.json', summary)
        # Return only our newly created evidence tree to the invoking user.
        if 'SUDO_UID' in os.environ:
            uid, gid = int(os.environ['SUDO_UID']), int(os.environ['SUDO_GID'])
            for p in [*out.rglob('*'), out]:
                os.chown(p, uid, gid, follow_symlinks=False)
    return 0 if summary['passed'] else 1


if __name__ == '__main__':
    sys.exit(main())
