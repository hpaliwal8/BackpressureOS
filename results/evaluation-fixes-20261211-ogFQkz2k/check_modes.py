"""Run one finite diagnostic per mode, sequentially on the guest; preserve each receipt."""
import json
from pathlib import Path
import subprocess

out = Path(__file__).resolve().parent
repo = out.parents[1]
short = out.parent / 'startup-policy-recheck-20261210-LIXmESY6/bpf-full/manifest.csv'
contended = out.parent / 'vm-reevaluation-20261210-RpyVrITt/evaluation/manifests/block-23-contended.csv'
matrix = []
for mode in ('full', 'cost', 'frozen', 'nice', 'linux', 'static', 'equal'):
    trial = out / ('full-arm64-105' if mode == 'full' else mode + '-short')
    run = ['/usr/bin/python3', str(repo/'scripts/run_pipeline.py'), '--manifest',
           str(contended if mode == 'full' else short), '--mode', mode, '--output', str(trial),
           '--static', '600,1000,1400', '--frozen', '1,1,1.25']
    if mode != 'linux':
        run = ['sudo', '-n', *run]
    if mode not in ('linux', 'nice'):
        run.append('--diagnostics')
    subprocess.run(run, check=True)
    checked = subprocess.run(['/usr/bin/python3', str(repo/'scripts/analyze_integration.py'),
                              '--run', str(trial), '--output', str(trial/'integration.json')])
    result = json.loads((trial/'integration.json').read_text())
    matrix.append({'mode': mode, 'directory': trial.name, 'passed': result['passed'],
                   'full_integration_verified': result['full_integration_verified'],
                   'issues': result['issues'], 'analyzer_exit': checked.returncode})
with (out/'mode-checks.json').open('x') as stream:
    json.dump(matrix, stream, indent=2)
    stream.write('\n')
raise SystemExit(0 if all(row['full_integration_verified'] for row in matrix) else 1)
