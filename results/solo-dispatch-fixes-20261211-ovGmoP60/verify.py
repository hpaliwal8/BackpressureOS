"""Reconcile build identities, raw trial evidence and saved gates for this fix."""
import csv
import hashlib
import json
from pathlib import Path
import sys
import tarfile

out = Path(__file__).resolve().parent
final = out/'final'
sys.path.insert(0, str(out.parents[1]/'scripts'))
from analyze_integration import analyze_run
from analyze_weight_step import analyze_trial
from run_campaign import BINARY_PATHS

def load(path):
    return json.loads(path.read_text())

def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

result = {'suites': {}, 'pipeline': {}, 'recorded_resume_adjustments': []}
binaries = load(final/'full-105/binary-sha256.json') | load(final/'solo/binary-sha256.json')
with tarfile.open(final/'build-artifacts.tar.gz') as archive:
    assert set(archive.getnames()) == set(binaries)
    for name, expected in binaries.items():
        assert hashlib.sha256(archive.extractfile(name).read()).hexdigest() == expected
result['build_artifacts_sha256'] = digest(final/'build-artifacts.tar.gz')

def check_runtime(path):
    recorded = load(path/'binary-sha256.json')
    expected = ({'target/release/weight-probe', 'crates/bpos-loader/target/release/bpos-loader',
                 'bpf/build/scx_bpos.bpf.o'} if (path/'protocol.json').is_file() else set(BINARY_PATHS))
    assert recorded == {name:binaries[name] for name in expected}

for name in ('solo', 'competition', 'steps', 'publication', 'competition-repeat'):
    suite = final/name
    check_runtime(suite)
    protocol = load(suite/'protocol.json')
    receipt = load(suite/'verification.json')
    assert receipt['after']['state'] == 'disabled' and not receipt['remaining_pins']
    trials = []
    for i in range(1, protocol['repetitions']+1):
        path = suite/f'trial-{i:02}'
        check = analyze_trial(path, protocol['suite'], protocol['worker_cpu'], require_cpu_charge=True,
                              bounded_slices=True, require_renewals=True, require_resume=True)
        assert json.loads(json.dumps(check)) == load(path/'analysis.json')
        assert check['passed'] == receipt['trials'][i-1]['passed']
        assert receipt['trials'][i-1]['cleanup_passed']
        trials.append({'trial':i, 'passed':check['passed'], 'violations':check['first_violations'],
                       'kernel_sha256':digest(path/'kernel.csv'), 'cpu_samples_sha256':digest(path/'cpu_samples.csv'),
                       'kernel_events':check['kernel_event_count'], 'kernel_counters':check['counters'],
                       'resume_cpu_ns':check['kernel_cpu_charge']['resume_cpu_ns'],
                       'phases':check['phases']})
        if check['kernel_cpu_charge']['resume_adjustments']:
            with (path/'kernel.csv').open() as stream:
                for row in csv.DictReader(stream):
                    if int(row['resume_cpu_ns']):
                        result['recorded_resume_adjustments'].append({'source':str(path.relative_to(out)),
                            'tid':int(row['tid']), 'exec_start_ns':int(row['exec_start_ns']),
                            'resume_cpu_ns':int(row['resume_cpu_ns'])})
    result['suites'][name] = {'passed':receipt['passed'], 'trials':trials}

for name in ('quiet-probe-scx', 'quiet-probe-linux', 'full-105', 'blocking-stress'):
    path = final/name
    check_runtime(path)
    run = load(path/'verification.json')
    check = analyze_run(path)
    assert json.loads(json.dumps(check)) == load(path/'integration.json')
    assert run['passed'] and run['cleanup_passed'] and check['passed']
    result['pipeline'][name] = {k:check[k] for k in ('passed','full_integration_verified','kernel_cpu_charge',
        'kernel_counters','kernel_event_count','manifest_sha256','input_sha256')}

result['switch_counts'] = load(final/'switch-result.json')
old = load(out.parent/'allocation-audit-20261211-D8Zy2cDZ/switch-result.json')
assert {v['manifest_sha256'] for v in [*old.values(), *result['switch_counts'].values()]} == {
    result['pipeline']['quiet-probe-scx']['manifest_sha256']}
result['recheck_sha256'] = digest(final/'recheck.json')
print(json.dumps(result, indent=2))
