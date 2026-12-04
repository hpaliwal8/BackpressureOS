#!/usr/bin/env python3
"""Read-only integrity/lifecycle audit after the 2026-11-30 reboot.

Only this new audit directory is written. No workload or aggregate performance
analysis is run. The frozen integration validator is used solely for gates.
"""
import ast
from collections import Counter
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[2]
OUT=Path(__file__).resolve().parent
CAMPAIGN=ROOT/'results/m5-evaluation-002'
KNOWN_PLAN='a96002cedfab4fd7fbd6a40caf1be00e108e3609f503602a43631a7a811c619a'

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def save(name,value):
    with (OUT/name).open('x') as stream:
        json.dump(value,stream,indent=2,allow_nan=False);stream.write('\n')
def inspect(path):
    raw=path.read_bytes()
    result={'sha256':hashlib.sha256(raw).hexdigest(),'bytes':len(raw)}
    if path.suffix in ('.json','.jsonl','.log','.csv','.diff','.py','.md','.txt','.sha256'):
        result.update(nul_bytes=raw.count(b'\0'),first_nul=raw.find(b'\0'),
                      trailing_nul_bytes=len(raw)-len(raw.rstrip(b'\0')))
    return result
def loaded(path):
    try:return json.loads(path.read_text()),None
    except Exception as error:return None,type(error).__name__+': '+str(error)

plan=json.loads((CAMPAIGN/'plan.json').read_text())
status=json.loads((CAMPAIGN/'campaign-status.json').read_text())
root_inventory={str(path.relative_to(ROOT)):inspect(path) for path in sorted(CAMPAIGN.iterdir()) if path.is_file()}
source_checks={};scripts={}
for category in ('runner_source_sha256','binary_sha256'):
    source_checks[category]={}
    for name,expected in plan[category].items():
        info=inspect(ROOT/name)
        source_checks[category][name]={**info,'expected_sha256':expected,'matches':info['sha256']==expected}
for path in sorted((ROOT/'scripts').glob('*.py')):
    info=inspect(path)
    try:ast.parse(path.read_bytes(),filename=str(path));info['syntax_error']=None
    except Exception as error:info['syntax_error']=type(error).__name__+': '+str(error)
    scripts[str(path.relative_to(ROOT))]=info
save('checkout-integrity.json',{'frozen':source_checks,'python_scripts':scripts})
save('campaign-files.json',root_inventory)

gate=(digest(CAMPAIGN/'plan.json')==KNOWN_PLAN==status['plan_sha256'] and
      (CAMPAIGN/'plan.sha256').read_text().split()[0]==KNOWN_PLAN and
      all(value['matches'] for group in source_checks.values() for value in group.values()))
if not gate:raise SystemExit('Frozen plan/helper/binary integrity failed; validator execution refused.')
sys.path.insert(0,str(ROOT/'scripts'))
from analyze_integration import analyze_run

manifests={}
for spec in plan['runs']:
    name=spec['manifest']
    if name in manifests:
        if manifests[name]['expected_sha256']!=spec['manifest_sha256']:
            raise ValueError('one planned manifest has conflicting expected hashes')
        continue
    path=CAMPAIGN/name
    info=inspect(path)
    manifests[name]={**info,'expected_sha256':spec['manifest_sha256'],'matches':info['sha256']==spec['manifest_sha256']}
save('planned-manifests.json',manifests)

amend=plan['analysis_amendment'];reused={entry['id']:entry for entry in amend['reused_runs']}
records=[];inventory={}
status_by_id={record['id']:record for record in status['records']}
attempted=[spec for spec in plan['runs'] if (CAMPAIGN/'runs'/spec['id']).exists()]
for index,spec in enumerate(plan['runs'],1):
    run=CAMPAIGN/'runs'/spec['id']
    if not run.exists():continue
    files={str(path.relative_to(run)):inspect(path) for path in sorted(run.rglob('*')) if path.is_file()}
    inventory[spec['id']]=files
    problems=[];saved_status=status_by_id.get(spec['id'])
    result={'index':index,'id':spec['id'],'status_listed_passed':bool(saved_status and saved_status.get('passed')),
            'saved_status':saved_status,'empty_files':[name for name,info in files.items() if info['bytes']==0],
            'nul_text_files':[name for name,info in files.items() if info.get('nul_bytes',0)],
            'problems':problems}
    if saved_status:
        for name,field in (('verification.json','receipt_sha256'),('integration.json','integration_sha256')):
            if files.get(name,{}).get('sha256')!=saved_status[field]:
                problems.append({'code':'status_artifact_hash_mismatch','file':name,'expected':saved_status[field],
                                 'actual':files.get(name,{}).get('sha256')})
    receipt,receipt_error=loaded(run/'verification.json')
    saved,saved_error=loaded(run/'integration.json')
    result['receipt_json_error']=receipt_error;result['integration_json_error']=saved_error
    if receipt_error:problems.append({'code':'receipt_unreadable','detail':receipt_error})
    elif not receipt.get('passed'):problems.append({'code':'receipt_not_passed','error':receipt.get('error')})
    if saved_error:problems.append({'code':'integration_unreadable','detail':saved_error})
    elif not saved.get('passed'):problems.append({'code':'saved_integration_not_passed','issues':saved.get('issues')})
    if files.get('manifest.csv',{}).get('sha256')!=spec['manifest_sha256']:
        problems.append({'code':'run_manifest_hash_mismatch'})
    if saved:
        for name,expected in saved.get('input_sha256',{}).items():
            if files.get(name,{}).get('sha256')!=expected:
                problems.append({'code':'saved_input_hash_mismatch','file':name,'expected':expected,
                                 'actual':files.get(name,{}).get('sha256')})
    for name,expected in (('binary-sha256.json',plan['binary_sha256']),
                          ('source-sha256.json',dict(plan['runner_source_sha256']))):
        if name=='source-sha256.json' and spec['id'] in reused:
            expected[amend['validator']['path']]=amend['validator']['old_sha256']
        actual,error=loaded(run/name)
        if error or not actual or any(actual.get(key)!=value for key,value in expected.items()):
            problems.append({'code':'archived_manifest_mismatch','file':name,'error':error})
    if spec['id'] in reused:
        proof=reused[spec['id']]
        expected=dict(proof['raw_file_sha256'])
        expected.update({'integration.json':proof['fresh_integration_sha256'],
                         'integration-original.json':proof['original_integration_sha256']})
        for name,value in expected.items():
            if files.get(name,{}).get('sha256')!=value:
                problems.append({'code':'amended_reuse_hash_mismatch','file':name})
    try:
        checked=analyze_run(run)
        result['current_validator']={key:checked.get(key) for key in
            ('passed','analysis_revision','full_integration_verified','issues','limitations',
             'terminal_acknowledgment_required_and_completed','runtime_worker_policy_recorded',
             'runtime_worker_identity_recorded','nice_lifecycle_skips')}
        result['current_validator']['completion_status']=checked.get('completion',{}).get('status')
        if not checked.get('passed'):problems.append({'code':'current_validation_failed','issues':checked.get('issues')})
    except Exception as error:
        result['current_validator']={'passed':False,'exception':type(error).__name__+': '+str(error)}
        problems.append({'code':'current_validator_exception','detail':result['current_validator']['exception']})
    result['integrity_and_validation_passed']=not problems
    records.append(result)
    if index%25==0 or problems:print(json.dumps({'audited_index':index,'id':spec['id'],'passed':not problems,'problem_count':len(problems)}),flush=True)

save('run-file-inventory.json',inventory)
save('run-audit.json',records)
original=json.loads((CAMPAIGN/'original-plan.json').read_text())
lineage={field:original.get(field)==plan.get(field) for field in
    ('schema','role','runs','configuration','binary_sha256','calibration_constants',
     'calibration_constants_sha256','primary','failure_policy')}
summary={'schema':'bpos-reboot-integrity-audit-v1','created_utc':datetime.now(timezone.utc).isoformat(),
    'boot_time_utc':subprocess.check_output(['uptime','-s'],text=True).strip(),
    'boot_id':Path('/proc/sys/kernel/random/boot_id').read_text().strip(),
    'campaign':str(CAMPAIGN),'campaign_sha256':digest(CAMPAIGN/'plan.json'),
    'original_plan_sha256':digest(CAMPAIGN/'original-plan.json'),
    'original_plan_hash_matches_amendment':digest(CAMPAIGN/'original-plan.json')==amend['original_plan_sha256'],
    'original_frozen_design_fields_unchanged':lineage,
    'failure_policy':plan['failure_policy'],'status_complete':status['complete'],
    'status_records':len(status['records']),'planned_runs':len(plan['runs']),
    'attempted_directories':len(attempted),
    'status_is_original_order_prefix':[x['id'] for x in status['records']]==[x['id'] for x in plan['runs'][:len(status['records'])]],
    'intact_status_listed_runs':sum(r['status_listed_passed'] and r['integrity_and_validation_passed'] for r in records),
    'damaged_status_listed_runs':[r['id'] for r in records if r['status_listed_passed'] and not r['integrity_and_validation_passed']],
    'unrecorded_attempts':[r['id'] for r in records if not r['status_listed_passed']],
    'all_frozen_helpers_and_binaries_match':gate,
    'all_planned_manifests_match':all(info['matches'] for info in manifests.values()),
    'python_syntax_or_nul_failures':[name for name,info in scripts.items() if info['syntax_error'] or info.get('nul_bytes') or not info['bytes']],
    'analysis_scope':'Integrity, manifest correspondence and existing integration lifecycle/correctness gates only. No condition comparisons, bootstrap, treatment effects or aggregate performance estimates.',
    'recommendation':'Preserve and mark this campaign interrupted/integrity-failed. Its missing/damaged planned runs block confirmatory effects under the frozen no-replacement policy. After documenting the interruption and verifying baseline, use a separately identified complete 630-run campaign with unchanged design, manifests, order, binaries, controls and sample size; no retuning or selective carryover. Preserve all prior attempts and disclose the fresh campaign as a full restart, not a continuation or replacement of individual failed runs.',
    'audit_source_sha256':digest(Path(__file__)),
    'audit_artifact_sha256':{path.name:digest(path) for path in OUT.iterdir() if path.is_file() and path.name!='audit-summary.json'}}
save('audit-summary.json',summary)
print(json.dumps({key:summary[key] for key in ('status_records','attempted_directories','intact_status_listed_runs','damaged_status_listed_runs','unrecorded_attempts','all_frozen_helpers_and_binaries_match','all_planned_manifests_match','python_syntax_or_nul_failures')}),flush=True)
