#!/usr/bin/env python3
"""Freeze a bounded precision-based block count from diagnostic pairs only.

Planning rule is specified before the pilot: at least 10, at most 30 blocks per
regime; target approximate 95% half-width <=10% of mean cost-only area using
1.96*pilot SD/sqrt(n). Three pilot pairs are a noisy variance estimate, so this
is an exploratory precision heuristic, not a power or coverage guarantee.
The same maximum required count is applied to all regimes and comparisons.
"""
import argparse
import json
import math
from pathlib import Path
import statistics

from analyze_campaign import MODES, analyze_campaign


def repetition_plan(plan_path):
    if json.loads(plan_path.read_text()).get('role') != 'pilot':
        raise ValueError('frozen pilot plan required')
    # Recompute metrics through the same checkpoint and raw-input checks used
    # for held-out analysis. A standalone analysis.json can be regenerated.
    campaign = analyze_campaign(plan_path)
    if campaign['role'] != 'pilot' or not campaign['complete']:
        problem = (campaign['issues'] or campaign['failures'] or ['wrong campaign role'])[0]
        raise ValueError(f'pilot verification failed: {problem}')

    config = campaign['configuration']
    regimes, blocks = config['rates'], config['blocks']
    if not regimes or type(blocks) is not int or blocks < 2:
        raise ValueError('pilot requires at least two blocks per regime')
    runs = campaign['runs']
    by_condition = {(run['regime'], run['block'], run['mode']): run for run in runs}
    expected = {(regime, block, mode) for regime in regimes
                for block in range(1, blocks + 1) for mode in ('cost', 'full')}
    if len(by_condition) != len(runs) or by_condition.keys() != expected:
        raise ValueError('pilot requires one cost and one full run per planned block and regime')

    rows = []
    for regime in regimes:
        differences, controls = [], []
        for block in range(1, blocks + 1):
            treatment = by_condition[regime, block, 'full']
            control = by_condition[regime, block, 'cost']
            if treatment['manifest_sha256'] != control['manifest_sha256']:
                raise ValueError(f'unpaired pilot manifests for {regime} block {block}')
            differences.append(treatment['primary'] - control['primary'])
            controls.append(control['primary'])
        sd = statistics.stdev(differences)
        mean_control = statistics.mean(controls)
        if mean_control <= 0:
            raise ValueError(f'pilot mean cost-only area must be positive for {regime}')
        requested = math.ceil((1.96 * sd / (.10 * mean_control))**2)
        rows.append({'regime': regime, 'pilot_pairs': blocks, 'paired_sd_request_ms': sd,
                     'mean_control_request_ms': mean_control, 'formula_required_blocks': requested})
    required = max(row['formula_required_blocks'] for row in rows)
    selected = max(10, min(30, required))
    return {'schema': 'bpos-repetition-plan-v1', 'blocks_per_regime': selected,
            'planned_runs': selected * len(regimes) * len(MODES),
            'pilot_plan_sha256': campaign['plan_sha256'], 'rule': __doc__, 'regimes': rows,
            'budget_cap_reached': required > 30,
            'assumption': 'Pilot cost/full variability guides all contrasts; H1/H3 variance was not estimated separately.',
            'analysis_source_sha256': campaign['analysis_source_sha256'],
            'input_sha256': {str(Path('runs', run['id'], name)): sha
                             for run in runs for name, sha in run['input_sha256'].items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--plan', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        result = repetition_plan(args.plan)
    except ValueError as error:
        parser.error(str(error))
    with args.output.open('x') as stream:
        json.dump(result, stream, indent=2, allow_nan=False)
        stream.write('\n')
    print(json.dumps({'blocks': result['blocks_per_regime'], 'runs': result['planned_runs'],
                      'cap_reached': result['budget_cap_reached']}))


if __name__=='__main__':main()
