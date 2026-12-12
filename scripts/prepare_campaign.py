#!/usr/bin/env python3
"""Create a new frozen campaign plan and exact per-block replay manifests.

Calibration and diagnostic pilot seeds are disjoint from held-out evaluation.
This command never launches work and refuses to replace an existing directory.
"""
import argparse
import hashlib
import json
from pathlib import Path
import random
import time

from run_campaign import ROOT, BINARY_PATHS, calibration_issue, digest
from workload_manifest import FULL_ROTATION_PHASES, generate, write_manifest

MODES=('linux','equal','static','cost','frozen','full','nice')
REGIMES={'quiet':40,'contended':105,'queue_building':160}
STATIC=('1000,1000,1000','750,1000,1250','600,900,1500','1250,1000,750')
FROZEN=('1,1,1','1,1,1.25','1,1,1.5','1,1,2')


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--role',choices=['calibration','pilot','evaluation'],required=True)
    p.add_argument('--blocks',type=int,required=True)
    p.add_argument('--constants',type=Path)
    p.add_argument('--seed-offset', type=int, default=0,
                   help='Shift the role-specific workload and random-order seeds for a new study.')
    args=p.parse_args()
    if not 1<=args.blocks<=100:p.error('blocks must be1..100')
    if args.role!='calibration' and args.constants is None:p.error('frozen calibration constants required')
    binary_hashes = {f:digest(ROOT/f) for f in BINARY_PATHS}
    constants_bytes = args.constants.read_bytes() if args.constants else None
    constants = json.loads(constants_bytes) if constants_bytes is not None else None
    if args.constants:
        issue = calibration_issue(constants, binary_hashes, require_full_rotation=True)
        if issue:
            p.error(issue)
    out=args.output.resolve();out.mkdir(parents=True,exist_ok=False)
    role_seed={'calibration':310000,'pilot':420000,'evaluation':530000}[args.role] + args.seed_offset
    rng=random.Random(role_seed)
    phases=FULL_ROTATION_PHASES if args.role=='calibration' else 6
    plan={'schema':'bpos-campaign-v1','role':args.role,'frozen_before_execution':True,
          'created_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
          'configuration':{'capacity':8,'worker_cpu':1,'control_cpu':0,'timeout':90,
                           'ops_per_ms':400000,'phase_seconds':3,'phases':phases,
                           'require_full_bottleneck_rotation':True,
                           'jitter_fraction':0.1,'rates':REGIMES,'blocks':args.blocks,
                           'order_seed':role_seed,'window_ns':1_500_000_000,
                           'instrumentation':'20ms authoritative observations and CSV; kernel ring events off'},
          'binary_sha256':binary_hashes,
          'runner_source_sha256':{f:digest(ROOT/f) for f in ['scripts/run_pipeline.py','scripts/run_campaign.py',
              'scripts/prepare_campaign.py','scripts/analyze_pipeline.py','scripts/workload_manifest.py',
              'scripts/analyze_integration.py','scripts/weight_step.py']},
          'calibration_constants':constants,
          'calibration_constants_sha256':hashlib.sha256(constants_bytes).hexdigest() if args.constants else None,
          'primary':'Mean of per-transition clipped unfinished-request area in1.5s, request*ms; one statistic per whole run.',
          'failure_policy':'Stop at the first failed run; preserve all attempts. No completion-only estimates, no silent replacement.',
          'runs':[]}
    for block in range(1,args.blocks+1):
        regimes=list(REGIMES);rng.shuffle(regimes)
        for regime in regimes:
            seed=role_seed+block*10+list(REGIMES).index(regime)
            name=f'manifests/block-{block:02}-{regime}.csv'
            rows=generate(400000,rate=REGIMES[regime],phase_seconds=3,phases=phases,seed=seed,jitter_fraction=.1)
            write_manifest(out/name,rows,{'role':args.role,'block':block,'regime':regime,
                           'seed':seed,'ops_per_ms':400000,'rate':REGIMES[regime],
                           'phase_seconds':3,'phases':phases,'jitter_fraction':.1})
            if args.role=='calibration':
                settings=[('static',s,'1,1,1.5',f'static-{i}') for i,s in enumerate(STATIC)]
                settings += [('frozen','1000,1000,1000',f,f'frozen-{i}') for i,f in enumerate(FROZEN)]
            else:
                modes=('cost','full') if args.role=='pilot' else MODES
                settings=[(m,constants['static'],constants['frozen'],m) for m in modes]
            rng.shuffle(settings)
            for mode,static,frozen,label in settings:
                plan['runs'].append({'id':f'b{block:02}-{regime}-{label}','block':block,'regime':regime,
                    'mode':mode,'label':label,'manifest':name,'manifest_sha256':digest(out/name),
                    'static':static,'frozen':frozen,'diagnostics':False})
    if args.role=='calibration':
        plan['selection_rule']='For each family, minimize arithmetic mean of per-block per-regime primary area divided by the same-block reference (static-0 or frozen-0); equal weight per regime/block; tie by candidate index. No held-out inputs.'
    (out/'plan.json').write_text(json.dumps(plan,indent=2)+'\n')
    (out/'plan.sha256').write_text(digest(out/'plan.json')+'  plan.json\n')
    print(json.dumps({'plan':str(out/'plan.json'),'runs':len(plan['runs']),'sha256':digest(out/'plan.json')}))


if __name__=='__main__':main()
