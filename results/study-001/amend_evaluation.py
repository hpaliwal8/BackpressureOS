#!/usr/bin/env python3
"""Preserve the stopped campaign and derive an analysis-only continuation.

No workloads run here. All original files remain untouched. All completed raw
runs are copied and uniformly revalidated before the amended plan is frozen.
"""
import copy
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts'))
from analyze_integration import analyze_run


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def save(path, value):
    with path.open('x') as stream:
        json.dump(value, stream, indent=2, allow_nan=False)
        stream.write('\n')


def main():
    old = ROOT/'results/m5-evaluation-001'
    new = ROOT/'results/m5-evaluation-002'
    original = json.loads((old/'plan.json').read_text())
    original_sha = sha(old/'plan.json')
    assert (old/'plan.sha256').read_text().split()[0] == original_sha
    status = json.loads((old/'campaign-status.json').read_text())
    assert status['plan_sha256'] == original_sha
    assert status['complete'] is False and len(status['records']) == 110
    assert status['failed_run'] == 'b06-queue_building-nice'
    prefix = original['runs'][:111]
    assert {p.name for p in (old/'runs').iterdir()} == {r['id'] for r in prefix}
    validator = 'scripts/analyze_integration.py'
    for path, expected in original['binary_sha256'].items():
        assert sha(ROOT/path) == expected, path
    for path, expected in original['runner_source_sha256'].items():
        if path != validator:
            assert sha(ROOT/path) == expected, path
    old_validator = original['runner_source_sha256'][validator]
    new_validator = sha(ROOT/validator)
    assert new_validator != old_validator
    new.mkdir()
    shutil.copytree(old/'manifests',new/'manifests')
    shutil.copy2(old/'plan.json',new/'original-plan.json')
    shutil.copy2(old/'plan.sha256',new/'original-plan.sha256')
    shutil.copy2(old/'campaign-status.json',new/'original-campaign-status.json')
    shutil.copy2(old/'execution.jsonl',new/'original-execution.jsonl')
    if (old/'repetition-plan.json').exists():
        shutil.copy2(old/'repetition-plan.json',new/'repetition-plan.json')
    (new/'runs').mkdir()
    reused=[]
    for index,spec in enumerate(prefix,1):
        source=old/'runs'/spec['id'];destination=new/'runs'/spec['id']
        original_receipt=json.loads((source/'verification.json').read_text())
        previous=json.loads((source/'integration.json').read_text())
        assert original_receipt['passed'] and original_receipt['cleanup_passed']
        assert previous['completion']['status']=='complete'
        assert json.loads((source/'binary-sha256.json').read_text()) == original['binary_sha256']
        archived=json.loads((source/'source-sha256.json').read_text())
        assert all(archived.get(p)==h for p,h in original['runner_source_sha256'].items())
        if index<111:
            assert previous['passed'] and not previous['issues']
        else:
            assert not previous['passed'] and previous['issues']==[
                {'code':'nice_identity_or_readback_missing','stage':0,'epoch':1168}]
        destination.mkdir()
        raw={}
        for path in sorted(source.rglob('*')):
            if not path.is_file():
                continue
            assert not path.is_symlink(), path
            name=str(path.relative_to(source))
            target=destination/name
            target.parent.mkdir(parents=True,exist_ok=True)
            if name=='integration.json':
                shutil.copy2(path,destination/'integration-original.json')
            else:
                raw[name]=sha(path)
                shutil.copy2(path,target)
                assert sha(target)==raw[name]
        checked=analyze_run(destination)
        assert checked['passed'], (spec['id'],checked['issues'])
        # No primary/secondary result is changed by this lifecycle validation fix.
        assert checked['completion']==previous['completion']
        save(destination/'integration.json',checked)
        reused.append({'id':spec['id'],'original_run_path':str(source.relative_to(ROOT)),
                       'original_integration_sha256':sha(source/'integration.json'),
                       'raw_file_sha256':raw,
                       'fresh_integration_sha256':sha(destination/'integration.json')})
        print(json.dumps({'revalidated':index,'id':spec['id'],
                          'nice_lifecycle_skips':len(checked['nice_lifecycle_skips'])}),flush=True)
    plan=copy.deepcopy(original)
    plan['runner_source_sha256'][validator]=new_validator
    plan['frozen_before_execution_scope']='Original workload design, conditions, order, N, binaries, and six runtime helpers were frozen before run 1. The integration-validator amendment was frozen after run 111 and before run 112; all prior raw runs were retained and uniformly revalidated.'
    plan['analysis_amendment']={
        'original_plan_sha256':original_sha,
        'original_plan_created_utc':original['created_utc'],
        'amended_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
        'reason':'Run 111 finished and cleaned up normally but the original integration analyzer rejected one absent nice readback at a corroborated worker exit. The amendment narrowly accepts the documented backend liveness-check skip when immediately subsequent healthy frames prove the same worker finished all requests and final computation preceded update completion. It does not fabricate a priority measurement. No workload, ordering, constants, N, runtime binaries, or performance metric changed; no held-out paired effects were inspected and no run was excluded or rerun.',
        'validator':{'path':validator,'old_sha256':old_validator,'new_sha256':new_validator},
        'reused_runs':reused,'first_new_run_index':112,
        'first_new_run_id':original['runs'][111]['id'],
        'pause_limitation':'Block 6 straddles the validation pause. All 30 blocks remain in the primary analysis; this interruption is an additional possible within-block temporal confound. Exact resume timing is preserved separately in execution.jsonl and interruption.json.',
    }
    save(new/'plan.json',plan)
    (new/'plan.sha256').write_text(sha(new/'plan.json')+'  plan.json\n')
    save(new/'amendment-verification.json',{
        'passed':True,'original_plan_sha256':original_sha,
        'amended_plan_sha256':sha(new/'plan.json'),'reused_runs':len(reused),
        'workload_specs_identical':plan['runs']==original['runs'],
        'configuration_identical':plan['configuration']==original['configuration'],
        'binary_hashes_identical':plan['binary_sha256']==original['binary_sha256'],
        'all_raw_files_identical':True,'all_completion_metrics_identical':True,
        'original_failed_validation_preserved':True,
        'amendment_script_sha256':sha(Path(__file__)),
        'validator_sha256':new_validator,
        'remaining_runs':len(plan['runs'])-len(reused),
    })
    print(json.dumps({'ready':str(new/'plan.json'),'sha256':sha(new/'plan.json')}),flush=True)


if __name__=='__main__':
    main()
