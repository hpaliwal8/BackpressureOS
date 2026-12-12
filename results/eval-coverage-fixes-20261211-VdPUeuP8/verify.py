"""Replay the archived gates and reconcile the repaired reports with the original raw evidence."""
from collections import Counter
import csv
import gzip
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
STUDY = OUT.parent / 'vm-reevaluation-20261210-RpyVrITt'
FINAL = OUT.parent / 'solo-dispatch-fixes-20261211-ovGmoP60' / 'final'
AUDIT = OUT.parent / 'policy-eval-audit-20261211-lhvjBu4U'
sys.path.insert(0, str(ROOT / 'scripts'))
from analyze_integration import analyze_run
from analyze_weight_step import analyze_trial
from run_campaign import calibration_issue
from workload_manifest import frozen_cohorts, frozen_windows_match, load_manifest, ITERATIONS


def read(path):
    return json.loads(path.read_bytes())


def csv_rows(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def allocation(path, suite):
    return analyze_trial(path, suite, 1, require_cpu_charge=True, bounded_slices=True,
                         require_renewals=True, require_resume=True)


def fault(label, filename, run, analyzer):
    original = read(AUDIT / 'gates.json')[label]
    assert original['altered_gate']['passed']
    assert sha(run / 'kernel.csv') == original['original_sha256']
    with TemporaryDirectory() as directory:
        dest = Path(directory)
        for path in run.iterdir():
            if path.name != 'kernel.csv':
                (dest / path.name).symlink_to(path)
        altered = dest / 'kernel.csv'
        altered.write_bytes(gzip.decompress((AUDIT / 'altered' / filename).read_bytes()))
        assert sha(altered) == original['altered_sha256']
        result = analyzer(dest)
    assert not result['passed'] and not result['kernel_cpu_charge']['verified']
    issues = result['violations'] if 'violations' in result else Counter(i['code'] for i in result['issues'])
    return {'original_kernel_sha256': original['original_sha256'], 'altered_kernel_sha256': original['altered_sha256'],
            'previously_passed': True, 'passed_after_fix': result['passed'], 'issue_counts': issues,
            'cpu': result['kernel_cpu_charge']}


def verify():
    samples, durations = {}, {}
    for name, suite in (('steps','steps'), ('competition-repeat','competition'), ('solo','solo'), ('publication','publication')):
        for trial in sorted((FINAL / name).glob('trial-*')):
            result = allocation(trial, suite)
            assert result['passed'] and result['kernel_cpu_charge']['verified'], result['violations']
            tag = str(trial.relative_to(FINAL))
            samples[tag] = {'kernel_sha256':sha(trial/'kernel.csv'), 'cpu_samples_sha256':sha(trial/'cpu_samples.csv'),
                            'cpu':result['kernel_cpu_charge']}
            if name == 'competition-repeat':
                for phase in result['phases']:
                    durations[f"{tag}/{phase['phase']}"] = phase['exhausted_switch_service']
    assert len(samples) == 8
    distribution = read(AUDIT/'competition.json')['competition_phases']
    assert durations.keys() == distribution.keys()
    for name, measured in durations.items():
        assert all(measured[k] == distribution[name][k] for k in ('intervals','median_cpu_ns','at_least_1_5_ms'))
    pipelines = {}
    for name in ('full-105', 'blocking-stress'):
        run = FINAL / name
        checked = analyze_run(run)
        assert checked['full_integration_verified'] and checked['kernel_cpu_charge']['vtime_regressions'] == 0
        pipelines[name] = {'kernel_sha256':sha(run/'kernel.csv'), 'cpu':checked['kernel_cpu_charge']}
    faults = {
        'vtime':fault('reset_between_physical_runs','reset-debt.kernel.csv.gz',FINAL/'full-105',analyze_run),
        'cpu':fault('missing_stage_c_probe_charge','zero-c-service.kernel.csv.gz',
                    FINAL/'competition-repeat/trial-01',lambda path: allocation(path,'competition'))}
    assert faults['vtime']['issue_counts'] == {'kernel_vtime_regressed_on_return':7131}
    assert faults['cpu']['issue_counts'] == {'kernel_worker_cpu_unverified':1}
    broken = next(w for w in faults['cpu']['cpu']['workers'].values() if w['stage'] == 2)
    assert broken['cpu_service_ns'] == 0 and broken['outside_bounds'] > 0

    old_paired = STUDY/'evaluation/analysis/paired-effects.csv'
    paired = OUT/'primary-replay/paired-effects.csv'
    original, replay = read(STUDY/'evaluation/analysis/analysis.json'), read(OUT/'primary-replay/analysis.json')
    assert replay['complete'] and len(replay['runs']) == 630 and len(replay['comparisons']) == 15
    assert paired.read_bytes() == old_paired.read_bytes()
    assert original['comparisons'] == replay['comparisons']
    assert all((old['id'],old['primary'],old['secondary']) == (new['id'],new['primary'],new['secondary'])
               for old,new in zip(original['runs'],replay['runs'],strict=True))
    diagnostic = OUT/'verified-diagnostics'
    groups = csv_rows(diagnostic/'diagnostic-groups.csv')
    assert read(diagnostic/'diagnostics.json')['complete_metric_groups']
    assert sha(diagnostic/'diagnostic-runs.csv') == sha(OUT/'december-diagnostics/diagnostic-runs.csv')
    assert sha(diagnostic/'stage-cohort-lags.csv') == sha(OUT/'december-diagnostics/stage-cohort-lags.csv')
    by_run = {r['id']:r for r in csv_rows(diagnostic/'diagnostic-runs.csv')}
    for r in replay['runs']:
        assert r['request_overlap']['two_or_more_unfinished_fraction'] == float(by_run[r['id']]['two_or_more_unfinished_fraction'])
    archived_contention = read(AUDIT/'contention.json')
    contention = {}
    for regime, expected in archived_contention.items():
        by_metric = {r['metric']:float(r['mean_of_runs']) for r in groups if r['mode']=='linux' and r['regime']==regime}
        contention[regime] = {k:by_metric[k] for k in ('sampled_two_or_more_runnable_fraction','two_or_more_unfinished_fraction')}
        for metric, source in (('sampled_two_or_more_runnable_fraction','multiple_runnable_dwell_ns'),
                               ('two_or_more_unfinished_fraction','multiple_unfinished_ns')):
            assert abs(by_metric[metric]-expected['mean_fraction_of_run'][source]) < 1e-12
    audited = read(AUDIT/'windows.json')
    for r in csv_rows(diagnostic/'stage-cohort-lags.csv'):
        if int(r['phase']) == 0:
            assert r['window_end_ns'] == r['stage_started_in_window'] == r['window_time_after_stage_start_ns'] == ''
            continue
        assert int(r['window_time_after_stage_start_ns']) == max(0, int(r['window_end_ns'])-int(r['observed_ns']))
    for r in groups:
        if r['metric'].endswith('_windows_without_stage_start'):
            stage = 'abc'.index(r['metric'][6])
            expected = audited['summary'][f"{r['regime']}/{r['mode']}"]
            assert int(r['total_windows']) == expected['started_at_or_after_window_end'][stage]
    directory = OUT/'calibration'
    plan, status = read(directory/'plan.json'), read(directory/'campaign-status.json')
    selection = read(directory/'selected-constants.json')
    assert status['complete'] and len(plan['runs']) == 48
    assert sha(directory/'plan.json') == selection['calibration_plan_sha256'] == status['plan_sha256']
    assert selection['planned_run_count'] == 48 and selection['scored_bottleneck_changes_per_run'] == ['C->A','A->B','B->C']
    assert calibration_issue(selection,plan['binary_sha256'],require_full_rotation=True) is None
    assert all(sha(ROOT/f) == h for f,h in plan['runner_source_sha256'].items())
    previous_manifests = {spec['manifest_sha256'] for role in ('calibration','pilot','evaluation')
                          for spec in read(STUDY/role/'plan.json')['runs']}
    assert previous_manifests.isdisjoint({spec['manifest_sha256'] for spec in plan['runs']})
    phase_changes = Counter()
    reached = Counter()
    requests = 0
    for spec, record in zip(plan['runs'],status['records'],strict=True):
        manifest = directory/spec['manifest']
        assert sha(manifest) == spec['manifest_sha256']
        cohorts = frozen_cohorts(manifest,plan['configuration'],spec['regime'])
        work = load_manifest(manifest)
        stages = ['ABC'[max(range(3),key=lambda s: work[i][ITERATIONS[s]])] for _,i,_ in cohorts]
        assert stages == list('CABC')
        phase_changes.update(f'{a}->{b}' for a,b in zip(stages,stages[1:]))
        assert spec['id'] == record['id'] and record['passed']
        run = directory/'runs'/spec['id']
        assert sha(run/'integration.json') == record['integration_sha256']
        assert sha(run/'verification.json') == record['receipt_sha256']
        receipt, integration = read(run/'verification.json'), read(run/'integration.json')
        assert receipt['passed'] and receipt['cleanup_passed'] and integration['passed']
        completion = integration['completion']
        assert frozen_windows_match(cohorts,completion)
        requests += completion['secondary']['completed_requests']
        starts = {(e['stage'],e['phase']):e['observed_ns'] for e in integration['stage_transitions']}
        for w in completion['primary']['transitions']:
            phase = w['phase']
            direction = stages[phase-1]+'->'+stages[phase]
            reached[f"{spec['regime']}/{direction}"] += starts['ABC'.index(stages[phase]),phase] < w['end_ns']
    old = read(OUT/'archived-calibration.json')
    assert old['scored_bottleneck_changes_per_run'] == ['C->A','A->B']
    legacy = read(STUDY/'calibration/selected-constants.json')
    assert (old['static'],old['frozen']) == (legacy['static'],legacy['frozen'])
    refused = calibration_issue(old,old['binary_sha256'],require_full_rotation=True)
    assert refused == 'calibration_missing_bottleneck_change'
    consumers = {}
    with TemporaryDirectory() as temp:
        for role in ('pilot','evaluation'):
            output = Path(temp)/role
            subprocess.run([sys.executable, str(ROOT/'scripts/prepare_campaign.py'), '--role',role,
                            '--blocks','1','--seed-offset','20000000','--constants',str(directory/'selected-constants.json'),
                            '--output',str(output)],check=True,capture_output=True)
            future = read(output/'plan.json')
            assert future['calibration_constants_sha256'] == sha(directory/'selected-constants.json')
            assert all((spec['static'],spec['frozen']) == (selection['static'],selection['frozen']) for spec in future['runs'])
            consumers[role] = {'one_block_planned_runs':len(future['runs']), 'constants_validated':True}
    return {'allocation_trials':samples,'pipeline_trials':pipelines,'faults':faults,'competition_phases':durations,
            'archived_held_out_runs':630,'identical_primary_comparisons':15,'paired_effects_sha256':sha(paired),
            'linux_contention':contention,'scored_windows_checked':3150,
            'calibration':{'runs':48,'completed_requests':requests,'scored_changes':phase_changes,
                           'new_bottleneck_started_in_window_out_of_16_per_cell':reached,
                           'static':selection['static'],'frozen':selection['frozen'],
                           'plan_sha256':status['plan_sha256'],'selection_sha256':sha(directory/'selected-constants.json'),
                           'normal_planner_checks':consumers},
            'legacy_calibration_in_new_design':refused}


if __name__ == '__main__':
    print(json.dumps(verify(), indent=2))
