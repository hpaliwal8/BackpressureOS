"""Audit the completed study against its frozen plans, checkpoints and raw journals."""
import csv
import hashlib
import json
import os
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path


STUDY = Path(__file__).resolve().parent
ROOT = STUDY.parents[1]


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def require(condition, label):
    if not condition:
        raise ValueError(label)


def verify_campaign(directory, freeze):
    plan = read(directory / 'plan.json')
    status = read(directory / 'campaign-status.json')
    plan_hash = digest(directory / 'plan.json')
    require(plan_hash == (directory / 'plan.sha256').read_text().split()[0] == status['plan_sha256'], directory)
    ids = [spec['id'] for spec in plan['runs']]
    journal = [json.loads(line)['id'] for line in (directory / 'execution.jsonl').read_text().splitlines()]
    require(status['complete'] and len(set(ids)) == len(ids) and journal == ids, directory / 'execution.jsonl')
    require([row['id'] for row in status['records']] == ids, directory / 'campaign-status.json')
    require(plan['binary_sha256'] == freeze['binary_sha256'], directory / 'plan.json')
    sources = {name: sha for name, sha in freeze['source_sha256'].items() if name != str((STUDY / 'study.py').relative_to(ROOT))}
    completions = 0
    for spec, checkpoint in zip(plan['runs'], status['records'], strict=True):
        run = directory / 'runs' / spec['id']
        require(checkpoint['passed'] and checkpoint['receipt_sha256'] == digest(run / 'verification.json'), run)
        require(checkpoint['integration_sha256'] == digest(run / 'integration.json'), run / 'integration.json')
        receipt = read(run / 'verification.json')
        require(receipt['passed'] and receipt['cleanup_passed'] and not receipt['cleanup_errors'], run / 'verification.json')
        expected_state = {'state': 'disabled', 'ops': None}
        require(receipt['before'] == receipt['after'] == expected_state and receipt['schedstats_before'] == receipt['schedstats_after'], run)
        require(receipt['remaining_pins'] == [] or (spec['mode'] == 'linux' and receipt['remaining_pins'] is None), run)
        require(read(run / 'binary-sha256.json') == freeze['binary_sha256'], run / 'binary-sha256.json')
        observed_sources = read(run / 'source-sha256.json')
        require(all(observed_sources.get(name) == sha for name, sha in sources.items()), run / 'source-sha256.json')
        require(digest(run / 'manifest.csv') == spec['manifest_sha256'] == receipt['manifest_sha256'], run / 'manifest.csv')
        integration = read(run / 'integration.json')
        require(integration['passed'] and not integration['issues'], run / 'integration.json')
        for name, sha in integration['input_sha256'].items():
            require(digest(run / name) == sha, run / name)
        trace = read(run / 'analysis.json')
        coverage = trace['coverage']
        with (run / 'requests.completions.csv').open('rb') as stream:
            count = sum(1 for _ in stream) - 1
        require(trace['valid_trace'] and trace['drained'] and not trace['issues'], run / 'analysis.json')
        require(count == coverage['expected_requests'] == coverage['arrival_records'] == coverage['completion_records'] == trace['secondary']['completed_requests'], run)
        require(trace['primary']['transition_count'] == plan['configuration']['phases'] - 1, run)
        completions += count
    return {'plan_sha256': plan_hash, 'verified_runs': len(ids), 'completed_requests': completions,
            'unique_workloads': len({spec['manifest_sha256'] for spec in plan['runs']})}


def main():
    freeze = read(STUDY / 'freeze.json')
    constants_path = ROOT / freeze['constants_path']
    constants = read(constants_path)
    require(digest(constants_path) == freeze['constants_sha256'] and constants['calibration_verified'], constants_path)
    require(digest(STUDY / 'frozen-build.tar.gz') == freeze['archive_sha256'], 'binary archive')
    phases = {'calibration': constants_path.parent, 'pilot': STUDY / 'pilot', 'evaluation': STUDY / 'evaluation'}
    campaigns = {role: verify_campaign(directory, freeze) for role, directory in phases.items()}
    require(campaigns['calibration']['plan_sha256'] == freeze['calibration_plan_sha256'], 'calibration plan')
    require(campaigns['pilot']['plan_sha256'] == freeze['pilot_plan_sha256'], 'pilot plan')
    previous = set()
    for name, sha in freeze['prior_manifest_plan_sha256'].items():
        path = ROOT / name
        require(digest(path) == sha, path)
        previous.update(run['manifest_sha256'] for run in read(path)['runs'])
    require(previous == set(freeze['previous_manifest_sha256']), 'previous manifests')
    for role in ('pilot', 'evaluation'):
        plan = read(phases[role] / 'plan.json')
        current = {run['manifest_sha256'] for run in plan['runs']}
        require(len(current) == 3 * plan['configuration']['blocks'] and current.isdisjoint(previous), role)
        previous.update(current)
    planned = read(phases['pilot'] / 'repetition-plan.json')
    analysis = read(phases['evaluation'] / 'analysis/analysis.json')
    heldout = campaigns['evaluation']
    require(analysis['plan_sha256'] == heldout['plan_sha256'] and analysis['complete'] and not analysis['failures'] and not analysis['issues'], 'held-out analysis')
    require(heldout['verified_runs'] == planned['planned_runs'] == analysis['usable_runs'] == analysis['planned_runs'], 'held-out run counts')
    require(heldout['completed_requests'] == sum(run['secondary']['completed_requests'] for run in analysis['runs']), 'held-out completions')
    comparisons = analysis['comparisons']
    require(len(comparisons) == 15 and all(c['status'] == 'complete' and c['estimate']['n_pairs'] == planned['blocks_per_regime'] for c in comparisons), 'paired comparisons')
    for name, sha in analysis['artifact_sha256'].items():
        require(digest(phases['evaluation'] / 'analysis' / name) == sha, name)
    intervals = [c['estimate']['ci95'] for c in comparisons]
    diagnostics = read(phases['evaluation'] / 'diagnostics/diagnostics.json')
    require(diagnostics['included_runs'] == heldout['verified_runs'] and diagnostics['regime_mode_groups'] == 21, 'diagnostic run counts')
    with (STUDY / 'guest-load.csv').open(newline='') as stream:
        guest_samples = sum(1 for _ in csv.DictReader(stream))
    result = {'verified_utc': datetime.now(UTC).isoformat(), 'campaigns': campaigns,
              'all_trial_checkpoints_reconciled': True, 'all_run_binary_and_source_digests_match': True,
              'all_integration_input_hashes_rechecked': True, 'scheduler_restored_every_trial': True,
              'fresh_pilot_and_heldout_manifests_disjoint': True, 'calibrated_static': constants['static'],
              'calibrated_frozen': constants['frozen'], 'pairs_per_comparison': planned['blocks_per_regime'],
              'complete_primary_comparisons': len(comparisons), 'intervals_below_zero': sum(hi < 0 for _, hi in intervals),
              'intervals_above_zero': sum(lo > 0 for lo, _ in intervals),
              'intervals_including_zero': sum(lo <= 0 <= hi for lo, hi in intervals),
              'diagnostic_groups': diagnostics['regime_mode_groups'], 'complete_diagnostic_metrics': diagnostics['complete_metric_groups'],
              'guest_load_samples': guest_samples, 'host_processing_cap': freeze['host_processing_cap'],
              'host_load': freeze['host_load'], 'native_linux_available': freeze['native_linux_available'],
              'verification_script_sha256': digest(Path(__file__))}
    with (STUDY / 'verification.json').open('x') as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write('\n')
    print(json.dumps(result))


def report():
    verification = read(STUDY / 'verification.json')
    evaluation = STUDY / 'evaluation'
    analysis = read(evaluation / 'analysis/analysis.json')
    pilot = read(STUDY / 'pilot/repetition-plan.json')
    rates = analysis['configuration']['rates']
    feedback = sorted((r for r in analysis['comparisons'] if r['hypothesis'] == 'H2_cost'), key=lambda r: rates[r['regime']])
    heldout = verification['campaigns']['evaluation']
    cdfs = read(evaluation / 'latency-distributions/distributions.json')
    require(cdfs['included_runs'] == heldout['verified_runs'] and cdfs['excluded_requests'] == 0, 'latency distributions')

    def signed(value):
        return f'{value:+,.0f}'.replace('-', '−')

    lines = ['# BP-OS VM evaluation', '',
             f"All {heldout['verified_runs']:,} held-out trials passed, completed {heldout['completed_requests']:,} requests and restored the guest scheduler. The study used {pilot['blocks_per_regime']} workload pairs per comparison and new workload seeds. [Verification](verification.json) · [Raw runs](evaluation/runs/)", '',
             '## What did live queue feedback change?', '',
             'Both policies use measured CPU cost. The full policy also responds to live queue pressure. The score counts unfinished requests over the 1.5 seconds after each offered workload change, averaged over five changes per run. A smaller score means less work waited or remained in service.', '',
             '| Offered requests/s | Full minus cost-only score (request-ms) | 95% interval (request-ms) |',
             '|---:|---:|---:|']
    for row in feedback:
        e = row['estimate']
        lo, hi = e['ci95']
        lines.append(f"| {rates[row['regime']]} | {signed(e['mean_difference'])} | {signed(lo)} to {signed(hi)} |")
    sizing = max(pilot['regimes'], key=lambda row: row['formula_required_blocks'])
    lines.extend(['', f"Across all 15 planned comparisons, {verification['intervals_below_zero']} intervals fell entirely below zero, {verification['intervals_above_zero']} entirely above zero, and {verification['intervals_including_zero']} included zero. These intervals resample whole pairs and are unadjusted for multiple comparisons. [All paired differences](evaluation/analysis/paired-effects.csv) · [Per-run outcomes and throughput](evaluation/analysis/run-metrics.csv)", ''])
    if pilot['budget_cap_reached']:
        lines.extend([f"The pilot estimated {sizing['formula_required_blocks']} pairs would be needed at {rates[sizing['regime']]} requests/s for the planned precision. The budget allowed {pilot['blocks_per_regime']}. Small effects may remain unresolved. [Pilot decision](pilot/repetition-plan.json)", ''])
    lines.extend(['## Scope and evidence', '',
                  f"The study ran {verification['campaigns']['calibration']['verified_runs']} verified calibration trials on these binaries and {verification['campaigns']['pilot']['verified_runs']} fresh pilot trials before releasing the held-out plan. Seven policies replayed the same workloads within each block. [Frozen inputs](freeze.json) · [Evaluation plan](evaluation/plan.json) · [Run chronology](stages.jsonl)", '',
                  'Three synthetic pipeline workers shared guest CPU 1 on ARM64 VirtualBox with Linux 7.0.0-48-generic. The controller and producer used guest CPU 0. The host CPU cap and load were unavailable, and the study had no physical Linux comparison. [Guest load](guest-load.csv) · [Queue and CPU diagnostics](evaluation/diagnostics/diagnostic-groups.csv) · [End-to-end latency distributions](evaluation/latency-distributions/latency-cdfs.pdf)', ''])
    with (STUDY / 'summary.md').open('x') as stream:
        stream.write('\n'.join(lines))


def after_primary():
    os.sched_setaffinity(0, {4})
    while True:
        events = [json.loads(line) for line in (STUDY / 'stages.jsonl').read_text().splitlines()]
        if events[-1]['event'] == 'stopped':
            raise RuntimeError(events[-1]['error'])
        if events[-1]['event'] == 'primary_complete':
            break
        time.sleep(50)
    freeze = read(STUDY / 'freeze.json')
    evaluation = STUDY / 'evaluation'
    subprocess.run([freeze['analysis_python'], str(ROOT / 'scripts/plot_latency_distributions.py'),
                    '--analysis', str(evaluation / 'analysis/analysis.json'), '--plan', str(evaluation / 'plan.json'),
                    '--output', str(evaluation / 'latency-distributions')], cwd=ROOT, check=True,
                   env=dict(os.environ, MPLCONFIGDIR=freeze['matplotlib_cache']))
    main()
    report()


if __name__ == '__main__':
    if sys.argv[1:] == ['--after-primary']:
        after_primary()
    elif not sys.argv[1:]:
        main()
    else:
        raise SystemExit('Usage: verify_study.py [--after-primary]')
