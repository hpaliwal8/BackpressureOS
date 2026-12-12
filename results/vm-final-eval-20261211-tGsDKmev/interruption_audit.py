"""Check attempt identities and raw evidence after the VM reboot, without scoring outcomes."""
import hashlib
import json
import os
import platform
import sys
from datetime import UTC, datetime
from pathlib import Path


OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from run_campaign import launch_prefix_length, load_checkpoint, verify_existing_attempt

prior = ROOT / 'results/vm-heldout-20261211-Hjz9pCQO'
directory = prior / 'evaluation'
plan_path = directory / 'plan.json'
plan = json.loads(plan_path.read_bytes())
plan_hash = hashlib.sha256(plan_path.read_bytes()).hexdigest()
ids = [spec['id'] for spec in plan['runs']]
records = load_checkpoint(directory / 'campaign-status.json', plan_hash, ids)
launched = launch_prefix_length(directory / 'execution.jsonl', ids)
errors = []
for spec, checkpoint in zip(plan['runs'], records):
    try:
        verify_existing_attempt(directory / 'runs' / spec['id'], spec, plan, checkpoint)
    except (OSError, ValueError, RuntimeError) as error:
        errors.append({'id': spec['id'], 'error': str(error)})
partial = directory / 'runs' / ids[len(records)]
receipt = json.loads((partial / 'verification.json').read_bytes())
freeze = json.loads((prior / 'freeze.json').read_bytes())
first = directory / 'runs' / ids[0] / 'environment.json'
result = {'at_utc': datetime.now(UTC).isoformat(), 'plan_sha256': plan_hash,
          'planned_runs': len(ids), 'launched': launched, 'checkpointed': len(records),
          'verified_checkpoint_inputs': len(records) - len(errors), 'checkpoint_issues': errors,
          'previous_boot_id': freeze['guest_boot_id'], 'previous_kernel': json.loads(first.read_bytes())['uname'][2],
          'boot_id': Path('/proc/sys/kernel/random/boot_id').read_text().strip(), 'kernel': platform.release(),
          'interrupted_run': partial.name, 'run_passed': receipt['passed'], 'cleanup': receipt.get('cleanup_passed'),
          'integration_receipt_present': (partial / 'integration.json').exists(),
          'incomplete_file_sizes': {name: (partial / name).stat().st_size for name in
                                    ('manifest.csv','requests.csv','weights.csv','requests.observations.csv','verification.json')},
          'previous_performance_estimates_computed_for_recovery': False, 'observations_carried_over': 0}
with (OUT / 'interruption-audit.json').open('x') as stream:
    json.dump(result, stream, indent=2)
    stream.write('\n')
    stream.flush()
    os.fsync(stream.fileno())
print(json.dumps({k: result[k] for k in ('checkpointed','verified_checkpoint_inputs','launched','interrupted_run','previous_kernel','kernel')}))
