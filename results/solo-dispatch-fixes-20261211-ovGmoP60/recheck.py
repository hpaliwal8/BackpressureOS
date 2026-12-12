"""Replay the prior audit against the corrected gates without changing archives."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile

out = Path(__file__).resolve().parent
root = out.parents[1]
prior = out.parent/'allocation-audit-20261211-D8Zy2cDZ/check.py'
spec = importlib.util.spec_from_file_location('audit', prior)
audit = importlib.util.module_from_spec(spec)
spec.loader.exec_module(audit)
from analyze_campaign import frozen_design_issues
from analyze_integration import analyze_run
from run_campaign import BINARY_PATHS, calibration_issue, run

result = {'previous_probe_sha256': audit.digest(prior), 'genuine_diagnostics': {}, 'calibration': {}}
for name in ('full-105','favor-a-repeat','favor-b-repeat','equal','three-favor-a','three-favor-b'):
    trial = audit.CURRENT/name
    receipt = analyze_run(trial)
    assert receipt['full_integration_verified'], receipt['issues']
    result['genuine_diagnostics'][name] = {
        'workers': receipt['kernel_cpu_charge']['workers'],
        'input_sha256': {k:receipt['input_sha256'][k] for k in ('kernel.csv', 'requests.observations.csv')}}
fault = audit.cpu_fault(audit.CURRENT/'full-105')
assert not any(fault[k] for k in ('passed','full_integration_verified','cpu_charges_verified'))
assert [i['stage'] for i in fault['issues'] if i['code'] == 'kernel_worker_cpu_unverified'] == [2]
result['fault_injection'] = fault

selection = audit.STUDY/'calibration/selected-constants.json'
constants = json.loads(selection.read_text())
binaries = {name:audit.digest(root/name) for name in BINARY_PATHS}
result['calibration'].update(selection_sha256=audit.digest(selection), calibrated_binaries=constants['binary_sha256'],
                             current_binaries=binaries)
for role in ('pilot','evaluation'):
    source = audit.STUDY/role/'plan.json'
    archived = json.loads(source.read_text())
    assert not frozen_design_issues(source, archived, audit.digest(source))
    assert calibration_issue(constants, binaries) == 'calibration_binary_hash_mismatch'
    with tempfile.TemporaryDirectory() as temp:
        work = Path(temp)
        target = work/'new'
        cmd = [sys.executable, str(root/'scripts/prepare_campaign.py'), '--role', role, '--blocks', '1',
               '--output', str(target), '--constants', str(selection)]
        attempted = subprocess.run(cmd, capture_output=True, text=True)
        assert attempted.returncode and 'calibration_binary_hash_mismatch' in attempted.stderr and not target.exists()
        stale = {**archived, 'binary_sha256': binaries}
        plan = work/'plan.json'
        plan.write_text(json.dumps(stale))
        (work/'plan.sha256').write_text(audit.digest(plan)+'  plan.json\n')
        issues = frozen_design_issues(plan, stale, audit.digest(plan))
        assert 'calibration_binary_hash_mismatch' in [i['code'] for i in issues]
        try:
            run(plan)
            raise AssertionError('stale selection escaped launch preflight')
        except ValueError as error:
            assert str(error) == 'calibration_binary_hash_mismatch'
        assert not (work/'execution.jsonl').exists()
        result['calibration'][role] = {'genuine_design_issues': [], 'source_plan_sha256': audit.digest(source),
            'prepare_exit': attempted.returncode, 'prepare_error': attempted.stderr.splitlines()[-1],
            'plan_created': False, 'offline_design_issues': issues, 'launch_rejected_before_journal': True}
print(json.dumps(result, indent=2))
