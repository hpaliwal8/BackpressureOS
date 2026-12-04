#!/usr/bin/env python3
"""Uniform analysis amendment of saved trials; never launches or modifies trials.

Uses the adjacent archived method. --output must not contain prior audit results.
No condition-effect estimates are read or computed by this audit.
"""
import argparse
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import tarfile

sys.path.insert(0,str(Path(__file__).resolve().parent/'method'))
from analyze_integration import analyze_run


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_new(path, value):
    with path.open('x') as stream:
        json.dump(value,stream,indent=2,sort_keys=True)
        stream.write('\n')


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    source=args.source.resolve();output=args.output.resolve()
    output.mkdir(exist_ok=True)
    analyses=output/'analyses';analyses.mkdir()
    started=datetime.now(timezone.utc).isoformat()
    original_files={str(p.relative_to(source)):sha(p) for p in source.rglob('*') if p.is_file()}
    plan=json.loads((source/'plan.json').read_text())
    status=json.loads((source/'campaign-status.json').read_text())
    expected_plan_sha=(source/'plan.sha256').read_text().split()[0]
    assert sha(source/'plan.json')==expected_plan_sha==status['plan_sha256']
    existing={p.name for p in (source/'runs').iterdir() if p.is_dir()}
    attempted=[run for run in plan['runs'] if run['id'] in existing]
    assert len(attempted)==len(existing)==111
    assert [run['id'] for run in attempted]==[run['id'] for run in plan['runs'][:111]]
    assert len(status['records'])==110 and status['failed_run']==attempted[-1]['id']
    method=Path(__file__).resolve().parent/'method'
    records=[];source_checks=0
    for trial in attempted:
        run=source/'runs'/trial['id']
        old=json.loads((run/'integration.json').read_text())
        receipt=json.loads((run/'verification.json').read_text())
        raw_hashes_match=all(sha(run/name)==value for name,value in old['input_sha256'].items())
        binaries=json.loads((run/'binary-sha256.json').read_text())
        binary_match=binaries==plan['binary_sha256']
        sources=json.loads((run/'source-sha256.json').read_text())
        runner_match=all(sources.get(name)==value for name,value in plan['runner_source_sha256'].items())
        archive_ok=True
        with tarfile.open(run/'source.tar.gz') as archive:
            for name,expected in sources.items():
                member=archive.extractfile(name)
                if member is None or hashlib.sha256(member.read()).hexdigest()!=expected:
                    archive_ok=False
                source_checks+=1
        result=analyze_run(run)
        destination=analyses/(trial['id']+'.json')
        write_new(destination,result)
        records.append({'id':trial['id'],'original_receipt_passed':receipt.get('passed'),
            'original_integration_passed':old['passed'],'amended_integration_passed':result['passed'],
            'original_issues':old['issues'],'amended_issues':result['issues'],
            'nice_lifecycle_skips':result['nice_lifecycle_skips'],
            'original_receipt_sha256':sha(run/'verification.json'),
            'original_integration_sha256':sha(run/'integration.json'),
            'amended_integration':str(destination.relative_to(output)),
            'amended_integration_sha256':sha(destination),
            'raw_input_hashes_match_original_analysis':raw_hashes_match,
            'amended_raw_input_hashes_unchanged':old['input_sha256']==result['input_sha256'],
            'completion_analysis_unchanged':old['completion']==result['completion'],
            'binary_hashes_match_original_plan':binary_match,
            'runner_hashes_match_original_plan':runner_match,
            'source_archive_matches_manifest':archive_ok})
    after={str(p.relative_to(source)):sha(p) for p in source.rglob('*') if p.is_file()}
    unchanged=original_files==after
    write_new(output/'original-input-sha256.json',original_files)
    checks=('raw_input_hashes_match_original_analysis','amended_raw_input_hashes_unchanged',
            'completion_analysis_unchanged','binary_hashes_match_original_plan',
            'runner_hashes_match_original_plan','source_archive_matches_manifest')
    summary={'schema':'bpos-analysis-amendment-audit-v1',
        'started_utc':started,'completed_utc':datetime.now(timezone.utc).isoformat(),
        'source_directory':str(source),'analysis_revision':'nice-exit-corroboration-v2',
        'original_plan_sha256':expected_plan_sha,'original_status_sha256':sha(source/'campaign-status.json'),
        'original_analyzer_sha256':plan['runner_source_sha256']['scripts/analyze_integration.py'],
        'amended_method_sha256':{p.name:sha(p) for p in method.iterdir() if p.is_file()},
        'audit_script_sha256':sha(Path(__file__)),
        'attempted_runs':len(records),'planned_total_runs':len(plan['runs']),
        'original_integration_passed':sum(r['original_integration_passed'] for r in records),
        'amended_integration_passed':sum(r['amended_integration_passed'] for r in records),
        'changed_integration_statuses':[r['id'] for r in records if r['original_integration_passed']!=r['amended_integration_passed']],
        'accepted_lifecycle_skip_count':sum(len(r['nice_lifecycle_skips']) for r in records),
        'all_original_files_unchanged':unchanged,'original_file_count':len(original_files),
        'archived_source_hashes_verified':source_checks,
        'uniform_all_attempted_runs':True,'reruns':0,'exclusions':[],
        'completion_metrics_unchanged':all(r['completion_analysis_unchanged'] for r in records),
        'effect_estimates_computed':False,
        'audit_passed':unchanged and all(r['amended_integration_passed'] and all(r[c] for c in checks) for r in records),
        'limits':['The original integration failure remains in its original directory.',
            'The exact worker exit timestamp and last nice value are unlogged. No successful setpriority or readback is inferred for a lifecycle skip.',
            'This is an explicitly versioned post-start analysis amendment, not the original frozen analyzer.',
            'This audit covers all 111 attempted trials, not the remaining 519 planned trials. It does not assess performance benefits.'],
        'records':records}
    write_new(output/'summary.json',summary)
    print(json.dumps({key:summary[key] for key in ('audit_passed','attempted_runs',
        'original_integration_passed','amended_integration_passed','accepted_lifecycle_skip_count',
        'all_original_files_unchanged','completion_metrics_unchanged')},indent=2))
    return 0 if summary['audit_passed'] else 1


if __name__=='__main__':
    raise SystemExit(main())
