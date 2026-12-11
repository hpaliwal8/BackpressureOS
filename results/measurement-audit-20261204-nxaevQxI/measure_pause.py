"""Live positive control. Pass a NEW output directory to repeat the experiment."""
import csv
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[2]
CLOCK = time.monotonic_ns


def read_rows(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def until(deadline):
    time.sleep(max(0, deadline - CLOCK()) / 1e9)


def measure(out, manifest, binary, pause):
    run = out / ('paused' if pause else 'baseline')
    run.mkdir()
    with (run / 'benchmark.log').open('x') as log, tempfile.TemporaryDirectory(dir='/dev/shm') as private:
        command = [str(binary), '--manifest', str(manifest), '--csv', str(run / 'requests.csv'),
                   '--telemetry', str(Path(private) / 'telemetry'), '--generator-cpu', '0',
                   '--worker-cpus', '1', '--capacity', '8', '--delay-ms', '700']
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        signal_times = {}
        try:
            if pause:
                arrivals_file = run / 'requests.arrivals.csv'
                timeout = CLOCK() + 3_000_000_000
                while CLOCK() < timeout and process.poll() is None:
                    if arrivals_file.exists():
                        arrivals = read_rows(arrivals_file)
                        if len(arrivals) == 120 and arrivals[-1].get('iterations_c'):
                            break
                    time.sleep(.005)
                else:
                    raise RuntimeError('complete intended schedule unavailable before intervention')
                transition = int(arrivals[60]['intended_ns'])
                until(transition - 30_000_000)
                signal_times['stop_sent_ns'] = CLOCK()
                process.send_signal(signal.SIGSTOP)
                while CLOCK() < transition:
                    pid, status = os.waitpid(process.pid, os.WUNTRACED | os.WNOHANG)
                    if pid and os.WIFSTOPPED(status):
                        break
                    time.sleep(.0002)
                else:
                    raise RuntimeError('benchmark stop unconfirmed before cohort start')
                signal_times['stop_confirmed_ns'] = CLOCK()
                until(transition + 370_000_000)
                signal_times['before_continue_ns'] = CLOCK()
                process.send_signal(signal.SIGCONT)
                signal_times['after_continue_ns'] = CLOCK()
            status = process.wait(timeout=10)
            if status:
                raise RuntimeError(f'benchmark exited with {status}')
        finally:
            if process.poll() is None:
                process.send_signal(signal.SIGCONT)
                process.terminate()
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
    (run / 'intervention.json').write_text(json.dumps(signal_times, indent=2) + '\n')
    args = [sys.executable, str(ROOT / 'scripts/analyze_pipeline.py'), '--manifest', str(manifest),
            '--arrivals', str(run / 'requests.arrivals.csv'), '--completions', str(run / 'requests.completions.csv'),
            '--output', str(run / 'analysis.json')]
    subprocess.run(args, check=True, stdout=subprocess.DEVNULL)
    analysis = json.loads((run / 'analysis.json').read_text())
    window, = analysis['primary']['transitions']
    result = dict(completed=analysis['secondary']['completed_requests'],
                  area_request_ms=window['area_request_ns'] / 1e6,
                  p95_latency_ms=analysis['secondary']['p95_latency_ms'])
    if pause:
        confirmed = signal_times['stop_confirmed_ns']
        resume = signal_times['before_continue_ns']
        start = window['start_ns']
        assert confirmed < start < resume < window['end_ns']
        finishes = [int(row['finished_ns']) for row in read_rows(run / 'requests.completions.csv')]
        assert not any(confirmed < t < resume for t in finishes)
        arrivals = [int(row['intended_ns']) for row in read_rows(run / 'requests.arrivals.csv')]
        during = [t for t in arrivals if start <= t < resume]
        # Even with instant service on resumption, these scheduled requests
        # must each be outstanding until the external process continues them.
        lower_bound = sum(resume - t for t in during)
        assert window['area_request_ns'] >= lower_bound > 0
        result.update(confirmed_pause_ms=(resume-confirmed)/1e6, arrivals_during_window_pause=len(during),
                      completions_during_confirmed_pause=0, area_lower_bound_request_ms=lower_bound/1e6)
    return result


def main():
    out = Path(sys.argv[1]).resolve()
    out.mkdir()
    manifest = out / 'manifest.csv'
    with manifest.open('x', newline='') as stream:
        writer = csv.writer(stream)
        writer.writerow(['id','phase','offset_ns','iterations_a','iterations_b','iterations_c'])
        for request in range(120):
            phase = request // 60
            costs = (2,3,4) if phase == 0 else (4,2,3)
            writer.writerow([request, phase, request * 25_000_000, *(60_000 * cost for cost in costs)])
    binary = ROOT / 'target/release/bpos-benchmark'
    result = {'binary_sha256':hashlib.sha256(binary.read_bytes()).hexdigest(),
              'manifest_sha256':hashlib.sha256(manifest.read_bytes()).hexdigest(),
              'backend':'ordinary Linux, three workers on CPU 1, generator/observer on CPU 0',
              'diagnostic_only':True}
    for pause, label in [(False, 'baseline'), (True, 'paused')]:
        result[label] = measure(out, manifest, binary, pause)
    assert result['baseline']['area_request_ms'] < result['paused']['area_lower_bound_request_ms']
    (out / 'verification.json').write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
