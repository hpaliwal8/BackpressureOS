#!/usr/bin/env python3
"""Analyze an immutable paired campaign; no workload execution or source mutation.

Each statistical replicate is a whole run/block, not a request or transition.
Any failed or absent planned pair suppresses that comparison rather than silently
conditioning on completed runs. Figures require matplotlib (analysis venv).
"""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path
import random
import re
import statistics

from analyze_integration import analyze_run
from run_campaign import calibration_issue, launch_prefix_length, ordered_checkpoint_records
from workload_manifest import frozen_cohorts, frozen_windows_match

COMPARISONS = (
    ('H1', 'cost', 'static'),
    ('H2_cost', 'full', 'cost'),
    ('H2_frozen', 'full', 'frozen'),
    ('mechanism', 'equal', 'linux'),
    ('H3', 'full', 'nice'),
)
MODES = ('linux', 'equal', 'static', 'cost', 'frozen', 'full', 'nice')
PRIMARY = 'mean_transition_area_request_ms'
VALIDATOR_PATH = 'scripts/analyze_integration.py'
RUNNER_HELPERS = ('scripts/run_pipeline.py','scripts/run_campaign.py',
                  'scripts/prepare_campaign.py','scripts/analyze_pipeline.py',
                  'scripts/workload_manifest.py',VALIDATOR_PATH,'scripts/weight_step.py')


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def percentile(values, fraction):
    ordered = sorted(values)
    position = (len(ordered)-1)*fraction
    low = int(position)
    high = min(low+1, len(ordered)-1)
    return ordered[low]+(ordered[high]-ordered[low])*(position-low)


def paired_bootstrap(differences, seed=20261130, resamples=20000):
    """Resample paired whole-run differences; never resample individual requests."""
    if not differences or any(not math.isfinite(value) for value in differences):
        raise ValueError('finite paired differences required')
    if resamples < 1:
        raise ValueError('resamples must be positive')
    result = {'n_pairs':len(differences), 'mean_difference':statistics.mean(differences),
              'ci95':None, 'seed':seed, 'resamples':resamples,
              'method':'Paired whole-block percentile bootstrap; unadjusted 95% interval.'}
    if len(differences) < 2:
        result['limitation'] = 'One pair does not estimate between-run uncertainty.'
        return result
    rng = random.Random(seed)
    n = len(differences)
    means = [sum(differences[rng.randrange(n)] for _ in range(n))/n for _ in range(resamples)]
    result['ci95'] = [percentile(means,.025),percentile(means,.975)]
    result['limitation'] = 'Small block counts and shared VM conditions limit bootstrap precision and generalization; intervals have no multiplicity adjustment.'
    return result


def group_summary(values):
    values = [value for value in values if value is not None and math.isfinite(value)]
    return {'n':len(values), 'mean':statistics.mean(values) if values else None,
            'sample_sd':statistics.stdev(values) if len(values)>1 else None,
            'min':min(values) if values else None, 'max':max(values) if values else None}


def valid_sha(value):
    return isinstance(value,str) and re.fullmatch('[0-9a-f]{64}',value) is not None


def amendment_design_issues(plan, plan_path=None):
    """An old validator hash is allowed only for a declared original-order prefix."""
    amendment = plan.get('analysis_amendment')
    if amendment is None:
        return []
    issues = []
    if not isinstance(amendment,dict):
        return [{'code':'analysis_amendment_invalid','detail':'expected an object'}]
    validator = amendment.get('validator')
    expected = plan.get('runner_source_sha256')
    if (not isinstance(validator,dict) or validator.get('path')!=VALIDATOR_PATH
            or not valid_sha(validator.get('old_sha256')) or not valid_sha(validator.get('new_sha256'))
            or validator.get('old_sha256')==validator.get('new_sha256')
            or not isinstance(expected,dict) or validator.get('new_sha256')!=expected.get(VALIDATOR_PATH)):
        issues.append({'code':'analysis_amendment_validator_invalid'})
    if (not valid_sha(amendment.get('original_plan_sha256'))
            or any(not isinstance(amendment.get(key),str) or not amendment[key].strip()
                   for key in ('original_plan_created_utc','amended_utc','reason'))):
        issues.append({'code':'analysis_amendment_lineage_missing_or_invalid'})
    reused = amendment.get('reused_runs')
    if not isinstance(reused,list) or any(not isinstance(entry,dict) for entry in reused):
        return issues+[{'code':'analysis_amendment_reused_runs_invalid'}]
    ids = [entry.get('id') for entry in reused]
    if (ids != [spec['id'] for spec in plan['runs'][:len(reused)]]
            or len(reused)>len(plan['runs']) or len(set(map(str,ids)))!=len(ids)
            or type(amendment.get('first_new_run_index')) is not int
            or amendment['first_new_run_index']!=len(reused)+1):
        issues.append({'code':'analysis_amendment_not_original_order_prefix'})
    for entry in reused:
        raw = entry.get('raw_file_sha256')
        safe_names = (isinstance(raw,dict) and bool(raw) and all(
            isinstance(name,str) and name not in ('','.','integration.json')
            and not Path(name).is_absolute() and '..' not in Path(name).parts
            and valid_sha(value) for name,value in raw.items()))
        if (not isinstance(entry.get('original_run_path'),str) or not entry['original_run_path']
                or not valid_sha(entry.get('original_integration_sha256'))
                or not valid_sha(entry.get('fresh_integration_sha256')) or not safe_names):
            issues.append({'code':'analysis_amendment_reuse_proof_invalid','id':entry.get('id')})
    if plan_path is not None:
        try:
            original_path = plan_path.parent/'original-plan.json'
            original_hash = digest(original_path)
            original = json.loads(original_path.read_text())
            recorded_hash = (plan_path.parent/'original-plan.sha256').read_text().split()[0]
            if original_hash!=amendment.get('original_plan_sha256') or recorded_hash!=original_hash:
                issues.append({'code':'analysis_amendment_original_plan_hash_mismatch'})
            if not isinstance(original,dict):
                raise ValueError('original plan must be an object')
            if original.get('created_utc')!=amendment.get('original_plan_created_utc'):
                issues.append({'code':'analysis_amendment_original_creation_mismatch'})
            for field in ('schema','role','runs','configuration','binary_sha256','calibration_constants',
                          'calibration_constants_sha256','primary','failure_policy'):
                if original.get(field)!=plan.get(field):
                    issues.append({'code':'analysis_amendment_changed_frozen_design','field':field})
            before = original.get('runner_source_sha256')
            if (not isinstance(before,dict) or set(before)!=set(RUNNER_HELPERS)
                    or not isinstance(expected,dict) or set(expected)!=set(RUNNER_HELPERS)
                    or not isinstance(validator,dict)
                    or before.get(VALIDATOR_PATH)!=validator.get('old_sha256')
                    or expected.get(VALIDATOR_PATH)!=validator.get('new_sha256')
                    or any(before.get(helper)!=expected.get(helper)
                           for helper in RUNNER_HELPERS if helper!=VALIDATOR_PATH)):
                issues.append({'code':'analysis_amendment_changed_runtime_helpers'})
        except (OSError,ValueError,IndexError) as error:
            issues.append({'code':'analysis_amendment_original_plan_missing_or_invalid','detail':str(error)})
    return issues


def run_provenance(spec, path, plan, integration_inputs):
    """Validate archived helpers and copied raw evidence without mutating either."""
    issues,hashes = [],{}
    details = {'reused':False,'runner_helpers_checked':False}
    expected = plan.get('runner_source_sha256')
    if expected is None:
        return issues,details,hashes
    if (not isinstance(expected,dict) or set(expected)!=set(RUNNER_HELPERS)
            or any(not valid_sha(value) for value in expected.values())):
        return [{'code':'runner_helper_manifest_invalid'}],details,hashes
    expected = dict(expected)
    reuse = None
    if plan.get('analysis_amendment') is not None and not amendment_design_issues(plan):
        amendment = plan['analysis_amendment']
        reuse = next((entry for entry in amendment['reused_runs'] if entry['id']==spec['id']),None)
        if reuse is not None:
            expected[VALIDATOR_PATH] = amendment['validator']['old_sha256']
            details.update(reused=True,original_run_path=reuse['original_run_path'])
    source_path = path/'source-sha256.json'
    try:
        hashes['source-sha256.json'] = digest(source_path)
        archived = json.loads(source_path.read_text())
        if not isinstance(archived,dict):
            raise ValueError('source hash manifest must be an object')
        for helper,value in expected.items():
            if archived.get(helper)!=value:
                issues.append({'code':'archived_runner_helper_mismatch','helper':helper,
                               'expected':value,'actual':archived.get(helper)})
        details.update(runner_helpers_checked=True,helper_count=len(expected),
                       validator_version='original' if reuse else 'amended_or_unmodified',
                       expected_validator_sha256=expected[VALIDATOR_PATH])
    except (OSError,ValueError) as error:
        issues.append({'code':'archived_runner_helpers_missing_or_invalid','detail':str(error)})
    if reuse is not None:
        raw = reuse['raw_file_sha256']
        required = set(integration_inputs)|{'source-sha256.json','binary-sha256.json'}
        missing = sorted(required-raw.keys())
        if missing:
            issues.append({'code':'reused_raw_proof_incomplete','missing_files':missing})
        for name,value in raw.items():
            try:
                actual = digest(path/name)
                hashes[name] = actual
                if actual!=value:
                    issues.append({'code':'reused_raw_file_hash_mismatch','file':name})
            except OSError as error:
                issues.append({'code':'reused_raw_file_missing','file':name,'detail':str(error)})
        for name,field in (('integration-original.json','original_integration_sha256'),
                           ('integration.json','fresh_integration_sha256')):
            try:
                hashes[name] = digest(path/name)
                if hashes[name]!=reuse[field]:
                    issues.append({'code':'reused_integration_hash_mismatch','file':name})
            except OSError as error:
                issues.append({'code':'reused_integration_missing','file':name,'detail':str(error)})
        details['raw_files_checked'] = len(raw)
    return issues,details,hashes


def campaign_checkpoints(plan_path, plan_sha256, run_ids):
    try:
        status = json.loads((plan_path.parent/'campaign-status.json').read_text())
    except (OSError, ValueError):
        status = None
    if not isinstance(status, dict):
        return {}, [{'code':'campaign_status_missing_or_invalid'}]

    issues = []
    if status.get('plan_sha256') != plan_sha256:
        issues.append({'code':'campaign_plan_hash_mismatch'})
    if status.get('complete') is not True:
        issues.append({'code':'campaign_execution_incomplete'})
    if status.get('failed_run') is not None:
        issues.append({'code':'campaign_run_failed','id':status['failed_run']})
    try:
        launch_prefix_length(plan_path.parent/'execution.jsonl', run_ids)
    except (OSError, ValueError) as error:
        issues.append({'code':'campaign_launch_journal_invalid','detail':str(error)})
    try:
        records = ordered_checkpoint_records(status, run_ids)
    except ValueError as error:
        return {}, issues + [{'code':'campaign_status_records_invalid','detail':str(error)}]
    if status.get('complete') is not (len(records) == len(run_ids)):
        issues.append({'code':'campaign_status_completion_mismatch'})
    return {record['id']: record for record in records}, issues


def frozen_design_issues(plan_path, plan, plan_sha256):
    """Check the execution commitment, not only a self-declared frozen flag.

    The sibling digest and campaign receipt preserve the plan used by the runner.
    Evaluation cardinality also checks the declared design, so removing an entire
    failed block cannot silently redefine the population of paired replicates.
    These local hashes detect ordinary edits; they are not external notarization.
    """
    issues = []
    if 'runner_source_sha256' in plan:
        helpers=plan['runner_source_sha256']
        if (not isinstance(helpers,dict) or set(helpers)!=set(RUNNER_HELPERS)
                or any(not valid_sha(value) for value in helpers.values())):
            issues.append({'code':'runner_helper_manifest_invalid'})
    issues.extend(amendment_design_issues(plan,plan_path))
    if plan.get('frozen_before_execution') is not True:
        issues.append({'code':'plan_not_frozen'})
    try:
        expected = (plan_path.parent/'plan.sha256').read_text().split()[0]
        if not valid_sha(expected) or expected != plan_sha256:
            issues.append({'code':'frozen_plan_hash_mismatch'})
    except (OSError, IndexError):
        issues.append({'code':'frozen_plan_hash_missing'})
    role = plan.get('role')
    if role not in ('calibration', 'pilot', 'evaluation'):
        issues.append({'code':'unknown_campaign_role'})
    if role in ('pilot', 'evaluation'):
        constants = plan.get('calibration_constants')
        issue = calibration_issue(constants, plan.get('binary_sha256'),
            require_full_rotation=plan['configuration'].get('require_full_bottleneck_rotation', False))
        if issue:
            issues.append({'code':issue})
        else:
            for spec in plan['runs']:
                for field in ('static','frozen'):
                    if spec.get(field) != constants[field]:
                        issues.append({'code':'evaluation_control_differs_from_frozen_calibration',
                                       'id':spec['id'],'field':field,
                                       'expected':constants[field],'actual':spec.get(field)})
    if role != 'evaluation':
        return issues

    configuration = plan.get('configuration', {})
    count = configuration.get('blocks')
    regimes = configuration.get('rates')
    valid_dimensions = (type(count) is int and count > 0 and isinstance(regimes, dict)
                        and bool(regimes) and all(isinstance(key,str) and key for key in regimes))
    if not valid_dimensions:
        issues.append({'code':'evaluation_design_dimensions_invalid'})
    else:
        required = {(regime, block, mode) for regime in regimes
                    for block in range(1,count+1) for mode in MODES}
        actual_conditions = Counter()
        malformed = []
        for spec in plan['runs']:
            if (type(spec.get('block')) is not int or not isinstance(spec.get('regime'), str)
                    or not isinstance(spec.get('mode'), str)):
                malformed.append(spec.get('id'))
                continue
            actual_conditions[(spec['regime'],spec['block'],spec.get('mode'))] += 1
        missing = sorted(required-actual_conditions.keys())
        duplicates = sorted(key for key,n in actual_conditions.items() if n != 1)
        unexpected = sorted(actual_conditions.keys()-required, key=str)
        if missing or duplicates or unexpected or malformed:
            issues.append({'code':'evaluation_plan_cardinality',
                           'expected_runs':len(required),'actual_runs':len(plan['runs']),
                           'missing':missing,'duplicates':duplicates,
                           'unexpected':unexpected,'malformed_run_ids':malformed})
    return issues


def paired_comparisons(specs, records, seed=20261130, resamples=20000):
    """Require every planned block in a regime before producing paired estimates."""
    lookup = defaultdict(list)
    blocks = defaultdict(set)
    for spec in specs:
        key = (str(spec['regime']),str(spec['block']),spec['mode'])
        lookup[key].append(spec)
        blocks[str(spec['regime'])].add(str(spec['block']))
    results = []
    for regime in sorted(blocks):
        for hypothesis,treatment,control in COMPARISONS:
            unavailable = []
            pairs = []
            for block in sorted(blocks[regime]):
                selected = []
                for mode in (treatment,control):
                    candidates = lookup[(regime,block,mode)]
                    if len(candidates)!=1:
                        unavailable.append({'block':block,'mode':mode,'reason':'missing_or_duplicate_planned_condition','count':len(candidates)})
                        selected.append(None)
                        continue
                    spec = candidates[0]
                    record = records.get(spec['id'])
                    if not record or not record.get('usable'):
                        unavailable.append({'block':block,'mode':mode,'run_id':spec['id'],'reason':'run_failed_or_missing'})
                        selected.append(None)
                        continue
                    selected.append(record)
                if any(record is None for record in selected):
                    continue
                a,b = selected
                if a['manifest_sha256']!=b['manifest_sha256']:
                    unavailable.append({'block':block,'reason':'paired_manifest_mismatch'})
                    continue
                pairs.append({'block':block,'treatment_run':a['id'],'control_run':b['id'],
                              'treatment':a['primary'],'control':b['primary'],
                              'difference':a['primary']-b['primary'],
                              'percent_difference':100*(a['primary']-b['primary'])/b['primary'] if b['primary'] else None})
            result = {'hypothesis':hypothesis,'regime':regime,'treatment':treatment,'control':control,
                      'planned_blocks':len(blocks[regime]),'status':'blocked' if unavailable else 'complete',
                      'unavailable':unavailable,'pairs':pairs if not unavailable else None,
                      'estimate':None,'percent_estimate':None,
                      'direction':'Treatment minus control; negative area differences favor treatment.'}
            if not unavailable:
                # Stable independent streams avoid coupling CIs to iteration order.
                stream_seed = seed+int(hashlib.sha256(f'{regime}/{hypothesis}'.encode()).hexdigest()[:12],16)
                result['estimate'] = paired_bootstrap([p['difference'] for p in pairs],stream_seed,resamples)
                if all(p['percent_difference'] is not None for p in pairs):
                    result['percent_estimate'] = paired_bootstrap([p['percent_difference'] for p in pairs],stream_seed,resamples)
            results.append(result)
    return results


def collect_run(spec, directory, plan, checkpoint):
    path = directory/'runs'/spec['id']
    record = {key:spec[key] for key in ('id','block','regime','mode')}
    record.update(usable=False, issues=[], manifest_sha256=spec['manifest_sha256'],run_path=str(path),
                  controls={key:spec.get(key) for key in ('static','frozen','diagnostics')},
                  primary=None, secondary=None, integration=None, input_sha256={})
    if not path.is_dir():
        record['issues'].append({'code':'run_directory_missing'})
        return record
    if checkpoint is None:
        record['issues'].append({'code':'run_checkpoint_missing'})
        return record
    if checkpoint.get('passed') is not True or not all(
        valid_sha(checkpoint.get(key)) for key in ('receipt_sha256', 'integration_sha256')
    ):
        record['issues'].append({'code':'run_checkpoint_invalid'})
        return record
    try:
        receipt_bytes = (path/'verification.json').read_bytes()
        integration_bytes = (path/'integration.json').read_bytes()
        for name, data, field in (
            ('verification.json', receipt_bytes, 'receipt_sha256'),
            ('integration.json', integration_bytes, 'integration_sha256'),
        ):
            if hashlib.sha256(data).hexdigest() != checkpoint[field]:
                record['issues'].append({'code':'checkpoint_receipt_hash_mismatch','file':name})
        if record['issues']:
            return record
        receipt = json.loads(receipt_bytes)
        saved = json.loads(integration_bytes)
        saved_inputs = saved.get('input_sha256') if isinstance(saved, dict) else None
        if (not isinstance(saved_inputs, dict) or not saved_inputs or saved.get('passed') is not True
                or not all(valid_sha(value) for value in saved_inputs.values())
                or saved_inputs.get('verification.json') != checkpoint['receipt_sha256']):
            record['issues'].append({'code':'checkpoint_integration_invalid'})
            return record
        integration = analyze_run(path)
        current_inputs = integration['input_sha256']
        changed = sorted(name for name in saved_inputs.keys() | current_inputs.keys()
                         if saved_inputs.get(name) != current_inputs.get(name))
        provenance_issues,provenance,provenance_hashes = run_provenance(
            spec,path,plan,current_inputs)
        record['issues'].extend(provenance_issues)
        record['provenance'] = provenance
        record['input_sha256'] = current_inputs.copy()
        record['input_sha256'].update(provenance_hashes)
        record['input_sha256']['integration.json'] = checkpoint['integration_sha256']
        if changed:
            record['issues'].append({'code':'checkpoint_input_hash_mismatch','files':changed})
            return record
        record['integration'] = {key:integration[key] for key in (
            'passed','full_integration_verified','issues','limitations','health_counts',
            'kernel_consumption_recorded','runtime_worker_policy_recorded',
            'runtime_worker_identity_recorded','terminal_acknowledgment_required_and_completed',
            'healthy_output_vectors','adaptive_policy_replay','controller_accounting','observer_accounting','controller_tick_gap_ms',
            'controller_cpu_ns_recorded','backend_update_us','map_update_us','observation_age_ms')}
        record['integration']['observer'] = integration['observer']
        record['integration']['analysis_revision'] = integration.get('analysis_revision')
        record['integration']['nice_lifecycle_skips'] = integration.get('nice_lifecycle_skips',[])
        record['integration']['kernel_cpu_charge'] = integration.get('kernel_cpu_charge')
        if not receipt.get('passed') or not integration['passed']:
            record['issues'].append({'code':'run_validation_failed','integration_issues':integration['issues']})
        if not all(integration[key] for key in ('runtime_worker_policy_recorded',
                                                'runtime_worker_identity_recorded',
                                                'terminal_acknowledgment_required_and_completed')):
            record['issues'].append({'code':'required_runtime_evidence_missing'})
        if spec.get('diagnostics') and not integration['full_integration_verified']:
            record['issues'].append({'code':'required_diagnostic_gate_failed'})
        if integration['manifest_sha256']!=spec['manifest_sha256'] or digest(path/'manifest.csv')!=spec['manifest_sha256']:
            record['issues'].append({'code':'manifest_differs_from_plan'})
        planned_manifest = directory/spec['manifest']
        if not planned_manifest.is_file() or digest(planned_manifest)!=spec['manifest_sha256']:
            record['issues'].append({'code':'planned_manifest_changed_or_missing'})
        configuration = receipt['configuration']
        if receipt['mode']!=spec['mode']:
            record['issues'].append({'code':'mode_differs_from_plan'})
        for field in ('static','frozen'):
            if field in spec and configuration.get(field)!=spec[field]:
                record['issues'].append({'code':'control_configuration_differs_from_plan','field':field})
        for field in ('capacity','worker_cpu','control_cpu','timeout'):
            if field in plan['configuration'] and configuration.get(field)!=plan['configuration'][field]:
                record['issues'].append({'code':'runtime_configuration_differs_from_plan','field':field})
        if bool(configuration.get('diagnostics'))!=bool(spec.get('diagnostics')):
            record['issues'].append({'code':'diagnostics_differs_from_plan'})
        if plan.get('binary_sha256'):
            binary_path=path/'binary-sha256.json'
            record['input_sha256']['binary-sha256.json']=digest(binary_path)
            if json.loads(binary_path.read_text())!=plan['binary_sha256']:
                record['issues'].append({'code':'binary_differs_from_frozen_plan'})
        completion = integration['completion']
        if completion['status']!='complete' or completion['primary'] is None:
            record['issues'].append({'code':'complete_transition_metric_missing'})
        elif completion['window_ns']!=plan['configuration'].get('window_ns'):
            record['issues'].append({'code':'incorrect_primary_window'})
        else:
            config = plan['configuration']
            try:
                cohorts = frozen_cohorts(path/'manifest.csv', config, spec['regime'])
            except ValueError as error:
                record['issues'].append({'code':'frozen_workload_mismatch','detail':str(error)})
                return record
            primary = completion['primary']
            if not frozen_windows_match(cohorts, completion):
                record['issues'].append({'code':'frozen_transition_windows_mismatch'})
                return record
            record['primary'] = primary[PRIMARY]
            record['transition_count'] = primary['transition_count']
            record['request_overlap'] = completion['request_overlap']
            record['secondary'] = completion['secondary']
            if 'admission_timing' in completion:
                record['admission_timing'] = completion['admission_timing']
        record['usable'] = not record['issues']
    except (OSError, ValueError, KeyError, TypeError, csv.Error) as error:
        record['issues'].append({'code':'run_analysis_input_error','detail':str(error)})
    return record


def run_metrics(record):
    integration=record.get('integration') or {}
    secondary=record.get('secondary') or {}
    observer=integration.get('observer') or {}
    accounting=integration.get('controller_accounting') or {}
    observer_cpu=integration.get('observer_accounting') or {}
    cpu_ms=accounting.get('cpu_ms')
    values={'primary_area_request_ms':record.get('primary'),
            'mean_latency_ms':secondary.get('mean_latency_ms'),
            'p95_latency_ms':secondary.get('p95_latency_ms'),
            'p99_latency_ms':secondary.get('p99_latency_ms'),
            'throughput_per_s':secondary.get('completed_throughput_per_s'),
            'controller_cpu_ms':cpu_ms,
            'observer_cpu_ms':observer_cpu.get('cpu_ms'),
            'observer_cpu_percent_of_observed_span':observer_cpu.get('cpu_percent_of_observed_span'),
            'controller_cpu_percent_of_observed_span':accounting.get('cpu_percent_of_observed_span'),
            'backend_update_p99_us':integration.get('backend_update_us',{}).get('p99'),
            'backend_update_mean_us':integration.get('backend_update_us',{}).get('mean'),
            'tick_gap_p99_ms':integration.get('controller_tick_gap_ms',{}).get('p99'),
            'observation_p99_us':observer.get('observation_duration_us',{}).get('p99'),
            'observation_mean_us':observer.get('observation_duration_us',{}).get('mean'),
            'sampled_two_or_more_runnable_fraction':observer.get('sampled_two_or_more_runnable_fraction'),
            'two_or_more_unfinished_fraction':(record.get('request_overlap') or {}).get('two_or_more_unfinished_fraction')}
    return ({key:record.get(key) for key in ('id','block','regime','mode','usable')} |
            {key:record.get('controls',{}).get(key) for key in ('static','frozen')} | values)


def analyze_campaign(plan_path, seed=20261130, resamples=20000):
    plan_path=Path(plan_path)
    plan_bytes=plan_path.read_bytes()
    plan=json.loads(plan_bytes)
    plan_sha256=hashlib.sha256(plan_bytes).hexdigest()
    specs=plan['runs']
    identifiers=[spec['id'] for spec in specs]
    if not specs or len(set(identifiers))!=len(identifiers):
        raise ValueError('plan requires nonempty uniquely named runs')
    if any(Path(identifier).name!=identifier or identifier in ('.','..') for identifier in identifiers):
        raise ValueError('run identifiers must be single path components')
    issues=frozen_design_issues(plan_path,plan,plan_sha256)
    checkpoints,checkpoint_issues=campaign_checkpoints(plan_path,plan_sha256,identifiers)
    issues.extend(checkpoint_issues)
    records={spec['id']:collect_run(spec,plan_path.parent,plan,checkpoints.get(spec['id']))
             for spec in specs}
    failures=[{'id':record['id'],'issues':record['issues']} for record in records.values() if not record['usable']]
    role=plan.get('role','unspecified')
    comparisons=paired_comparisons(specs,records,seed,resamples) if role=='evaluation' else []
    metrics=[run_metrics(record) for record in records.values()]
    groups=defaultdict(list)
    for metric in metrics:
        fixed=metric['static'] if metric['mode']=='static' else metric['frozen'] if metric['mode']=='frozen' else None
        groups[(str(metric['regime']),metric['mode'],fixed)].append(metric)
    grouped=[]
    for (regime,mode,fixed),rows in sorted(groups.items()):
        numeric=[key for key in rows[0] if key not in ('id','block','regime','mode','usable','static','frozen')]
        complete=all(row['usable'] for row in rows)
        # No aggregate estimate conditional on survival of failed planned runs.
        grouped.append({'regime':regime,'mode':mode,'fixed_configuration':fixed,'planned_runs':len(rows),'all_usable':complete,
                        'metrics':{key:group_summary([r[key] for r in rows]) for key in numeric} if complete else None})
    if role=='evaluation':
        for regime in {str(spec['regime']) for spec in specs}:
            for mode,field in (('static','static'),('frozen','frozen')):
                choices={spec.get(field) for spec in specs if str(spec['regime'])==regime and spec['mode']==mode}
                if len(choices)!=1 or None in choices:
                    issues.append({'code':'evaluation_control_not_fixed','regime':regime,'mode':mode})
        if any(comparison['status']!='complete' for comparison in comparisons):
            issues.append({'code':'paired_comparisons_incomplete'})
        invalid_design=[issue for issue in issues if issue['code']!='paired_comparisons_incomplete']
        if invalid_design:
            for comparison in comparisons:
                comparison.update(status='blocked',pairs=None,estimate=None,percent_estimate=None)
                comparison['unavailable'].append({'reason':'invalid_experimental_design','issues':invalid_design})
    complete=not failures and not issues
    return {'schema':'bpos-campaign-analysis-v1','role':role,'complete':complete,
            'issues':issues,'failures':failures,'planned_runs':len(specs),
            'usable_runs':sum(record['usable'] for record in records.values()),
            'plan_sha256':plan_sha256,'configuration':plan['configuration'],
            'analysis_amendment':plan.get('analysis_amendment'),
            'analysis_source_sha256':{name:digest(Path(__file__).with_name(name)) for name in
                                      ('analyze_campaign.py','run_campaign.py','analyze_integration.py',
                                       'analyze_pipeline.py','workload_manifest.py')},
            'primary_metric':{'name':PRIMARY,'unit':'request*ms','window_ns':1_500_000_000,
                              'replicate':'One whole replay run per condition in each paired block.',
                              'failure_rule':'Any unavailable planned pair blocks that regime/comparison; no complete-case effect is substituted.'},
            'bootstrap':{'seed':seed,'resamples':resamples,'confidence':.95,'method':'paired percentile'},
            'comparisons':comparisons,'runs':list(records.values()),'run_metrics':metrics,'groups':grouped,
            'interpretation':[
                'Negative paired area differences favor the named treatment; confidence intervals are unadjusted and descriptive.',
                'Request/transition samples within a run are not independent replicates.',
                'Latency quantiles and throughput are secondary per-run summaries; requests are not pooled across blocks.',
                'Controller CPU includes startup and cleanup; its ratio uses the offered-work-to-drain interval and is labeled accordingly.',
                'Sampled scheduler policy and queue/runnable state do not provide continuous tracing.',
                'Diagnostics-off evaluation retains publication readback, identity, and lifecycle checks; BPF consumption is separately established by diagnostics-on integration trials.',
                'Linux nice uses discrete priorities and a different scheduling mechanism; matching control intent does not imply matching CPU shares.',
            ]}


def write_csv(path,rows):
    if not rows:
        path.write_text('')
        return
    with path.open('x',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)


def create_figures(result, output):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.size':9,'axes.spines.top':False,'axes.spines.right':False,
                         'pdf.fonttype':42,'savefig.dpi':160})
    figures=[]
    def save(figure,name):
        figure.tight_layout()
        for suffix in ('pdf','png'):
            filename=f'{name}.{suffix}'
            figure.savefig(output/filename,bbox_inches='tight')
            figures.append(filename)
        plt.close(figure)
    comparisons=result['comparisons']
    if comparisons:
        fig,axis=plt.subplots(figsize=(9,max(3,len(comparisons)*.42)))
        labels=[]
        for index,comparison in enumerate(comparisons):
            labels.append(f"{comparison['regime']}: {comparison['treatment']} − {comparison['control']}")
            estimate=comparison['estimate']
            if estimate:
                mean=estimate['mean_difference'];ci=estimate['ci95']
                axis.scatter([mean],[index],color='#205c82',s=28,zorder=3)
                if ci:axis.plot(ci,[index,index],color='#205c82',linewidth=2)
                axis.annotate(f" n={estimate['n_pairs']}",(mean,index),xytext=(5,5),textcoords='offset points',fontsize=7)
            else:axis.text(.02,index,'Unavailable: planned pair failed or missing',transform=axis.get_yaxis_transform(),color='#a52a2a',fontsize=8)
        axis.axvline(0,color='#888888',linewidth=1)
        axis.set_yticks(range(len(labels)),labels);axis.invert_yaxis()
        axis.set_xlabel('Paired mean area difference (request·ms); negative favors treatment')
        axis.set_title('Paired whole-run effects (95% bootstrap intervals where estimable)')
        save(fig,'paired-effects')
    regimes=sorted({str(row['regime']) for row in result['run_metrics']})
    fig,axes=plt.subplots(1,max(1,len(regimes)),figsize=(max(6,len(regimes)*5),4),squeeze=False)
    for axis,regime in zip(axes[0],regimes):
        rows=[row for row in result['run_metrics'] if str(row['regime'])==regime]
        for index,mode in enumerate(MODES):
            selected=[row for row in rows if row['mode']==mode and row['usable']]
            offsets=[(i-(len(selected)-1)/2)*.045 for i in range(len(selected))]
            axis.scatter([index+offset for offset in offsets],[row['primary_area_request_ms'] for row in selected],s=25,alpha=.8)
        axis.set_xticks(range(len(MODES)),MODES,rotation=35);axis.set_title(regime)
        axis.set_ylabel('Mean 1.5 s transition area (request·ms)')
    fig.suptitle('Individual whole-run outcomes; missing runs remain listed in analysis.json')
    save(fig,'individual-run-area')
    fig,axes=plt.subplots(1,2,figsize=(11,4))
    for axis,field,title in zip(axes,('controller_cpu_ms','backend_update_p99_us'),('Controller total CPU (ms)','Backend update p99 (µs)')):
        for offset,regime in enumerate(regimes):
            for index,mode in enumerate(MODES):
                selected=[row[field] for row in result['run_metrics'] if str(row['regime'])==regime and row['mode']==mode and row['usable'] and row[field] is not None]
                axis.scatter([index+(offset-(len(regimes)-1)/2)*.18]*len(selected),selected,label=regime if index==0 else None,s=22,alpha=.8)
        axis.set_xticks(range(len(MODES)),MODES,rotation=35);axis.set_ylabel(title)
        axis.legend(frameon=False)
    fig.suptitle('Per-run controller measurements; observer durations are in the JSON/CSV summary')
    save(fig,'controller-overhead')
    return figures


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True,help='New directory; existing artifacts are never replaced')
    parser.add_argument('--seed',type=int,default=20261130)
    parser.add_argument('--resamples',type=int,default=20000)
    args=parser.parse_args()
    result=analyze_campaign(args.plan,args.seed,args.resamples)
    args.output.mkdir(parents=True,exist_ok=False)
    write_csv(args.output/'run-metrics.csv',result['run_metrics'])
    effects=[]
    for comparison in result['comparisons']:
        estimate=comparison['estimate'] or {}
        ci=estimate.get('ci95') or [None,None]
        effects.append({key:comparison[key] for key in ('hypothesis','regime','treatment','control','status','planned_blocks')} |
                       {'n_pairs':estimate.get('n_pairs'),'mean_difference':estimate.get('mean_difference'),'ci95_low':ci[0],'ci95_high':ci[1]})
    write_csv(args.output/'paired-effects.csv',effects)
    try:
        result['figures']=create_figures(result,args.output)
    except ImportError as error:
        result['figures']=[]
        result['figure_error']=str(error)
    result['artifact_sha256']={path.name:digest(path) for path in args.output.iterdir() if path.is_file()}
    with (args.output/'analysis.json').open('x') as stream:
        json.dump(result,stream,indent=2,allow_nan=False);stream.write('\n')
    print(json.dumps({'output':str(args.output),'complete':result['complete'],'usable_runs':result['usable_runs'],
                      'planned_runs':result['planned_runs'],'failures':len(result['failures']),'figures':len(result['figures'])}))
    return 0 if result['complete'] and not result.get('figure_error') else 1


if __name__=='__main__':
    raise SystemExit(main())
