"""Replay the corrected mode and allocation gates from raw files, without attaching a scheduler."""
import hashlib
import json
from pathlib import Path
import sys

out = Path(__file__).resolve().parent
sys.path.insert(0, str(out.parents[1] / 'scripts'))
from analyze_integration import analyze_run
from analyze_weight_step import analyze_trial
from analyze_pipeline import verify_metric_input_hashes


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_text())


checks = []
for row in read(out/'mode-checks.json'):
    path = out / row['directory']
    receipt = read(path/'verification.json')
    assert receipt['passed'] and receipt['cleanup_passed'] and receipt['after']['state'] == 'disabled'
    assert receipt['remaining_pins'] in (None, [])
    original = read(path/'integration.json')
    checked = json.loads(json.dumps(analyze_run(path)))
    assert original == checked and checked['full_integration_verified'] and not checked['issues']
    for name, sha in checked['input_sha256'].items():
        assert digest(path/name) == sha
    assert checked['completion'] == read(path/'analysis.json')
    verify_metric_input_hashes(path, receipt, checked['completion']['input_sha256'], digest)
    checks.append({'mode': row['mode'], 'path': path.name, 'integration_sha256': digest(path/'integration.json'),
                   'admitted_requests': checked['completion']['admission_timing']['admitted_requests'],
                   'policy_replay': checked['adaptive_policy_replay'], 'kernel_charge': checked['kernel_cpu_charge']})
assert len(checks) == 7
alloc = []
for path in sorted((out/'steps-arm64').glob('trial-*')):
    found = json.loads(json.dumps(analyze_trial(path, 'steps', 1, require_cpu_charge=True)))
    assert found == read(path/'analysis.json') and found['passed']
    assert found['kernel_cpu_charge']['verified']
    alloc.append({'trial': path.name, 'events': found['kernel_event_count'],
                  'max_share_error_percentage_points': max(abs(x) for phase in found['phases'] for x in phase.get('error_pp', []))})
assert len(alloc) == 3
assert read(out/'correctness/verification.json')['suite_gate_passed']
assert read(out/'steps-arm64/verification.json')['passed']
assert len(read(out/'correctness/verification.json')['cases']) == 9
proof = read(out/'full-arm64-105-cpu-accounting.json')
for name, sha in proof['input_sha256'].items():
    assert digest(out/'full-arm64-105'/name) == sha
units = (out/'python-final.log').read_text()
assert units.rstrip().endswith('OK')
raw_hashes = {str(path.relative_to(out)): digest(path) for path in sorted(out.rglob('*'))
              if path.is_file() and path.name not in ('verification-index.json', 'summary.md')}
print(json.dumps({'seven_mode_replays': checks, 'three_step_replays': alloc, 'payload_sha256': raw_hashes}, indent=2))
