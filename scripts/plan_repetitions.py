#!/usr/bin/env python3
"""Freeze a bounded precision-based block count from diagnostic pairs only.

Planning rule is specified before the pilot: at least10, at most30 blocks per
regime; target approximate95% half-width <=10% of mean cost-only area using
1.96*pilot SD/sqrt(n). Three pilot pairs are a noisy variance estimate, so this
is an exploratory precision heuristic, not a power or coverage guarantee.
The same maximum required count is applied to all regimes and comparisons.
"""
import argparse
import json
import math
from pathlib import Path
import statistics

from run_campaign import digest


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--plan',type=Path,required=True)
    p.add_argument('--output',type=Path,required=True)
    args=p.parse_args();plan=json.loads(args.plan.read_text());base=args.plan.parent
    if plan['role']!='pilot' or (base/'plan.sha256').read_text().split()[0]!=digest(args.plan):
        raise ValueError('frozen pilot plan required')
    status=json.loads((base/'campaign-status.json').read_text())
    if not status['complete'] or status['plan_sha256']!=digest(args.plan):raise ValueError('pilot incomplete')
    by={}
    for spec in plan['runs']:
        directory=base/'runs'/spec['id']
        receipt=json.loads((directory/'verification.json').read_text())
        integration=json.loads((directory/'integration.json').read_text())
        data=json.loads((directory/'analysis.json').read_text())
        if not receipt['passed'] or not integration['passed'] or data['status']!='complete':
            raise ValueError('invalid pilot run')
        by[(spec['regime'],spec['block'],spec['mode'])]=(data['primary']['mean_transition_area_request_ms'],spec['manifest_sha256'])
    rows=[]
    for regime in plan['configuration']['rates']:
        differences=[];controls=[]
        for block in range(1,plan['configuration']['blocks']+1):
            (a,ha),(b,hb)=by[(regime,block,'full')],by[(regime,block,'cost')]
            if ha!=hb:raise ValueError('unpaired pilot manifests')
            differences.append(a-b);controls.append(b)
        sd=statistics.stdev(differences);control=statistics.mean(controls)
        requested=math.ceil((1.96*sd/(.10*control))**2)
        rows.append({'regime':regime,'pilot_pairs':len(differences),'paired_sd_request_ms':sd,
                     'mean_control_request_ms':control,'formula_required_blocks':requested})
    required=max(r['formula_required_blocks'] for r in rows)
    selected=max(10,min(30,required))
    result={'schema':'bpos-repetition-plan-v1','blocks_per_regime':selected,'planned_runs':selected*3*7,
            'pilot_plan_sha256':digest(args.plan),'rule':__doc__,'regimes':rows,
            'budget_cap_reached':required>30,'assumption':'Pilot cost/full variability guides all contrasts; H1/H3 variance was not estimated separately.',
            'input_sha256':{str(p.relative_to(base)):digest(p) for p in base.glob('runs/*/*.json')}}
    with args.output.open('x') as f:json.dump(result,f,indent=2);f.write('\n')
    print(json.dumps({'blocks':selected,'runs':selected*21,'cap_reached':required>30}))


if __name__=='__main__':main()
