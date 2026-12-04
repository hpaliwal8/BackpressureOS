#!/usr/bin/env python3
"""Resume the unchanged workload design after a documented validator amendment."""
import hashlib
import json
from pathlib import Path
import subprocess
import time

ROOT=Path(__file__).resolve().parents[2]
OUT=Path(__file__).resolve().parent
CAMPAIGN=ROOT/'results/m5-evaluation-002'
PY='/tmp/bpos-analysis-venv/bin/python'


def save(path,value):
    with path.open('x') as stream:
        json.dump(value,stream,indent=2);stream.write('\n')


def step(name,arguments):
    command=['taskset','-c','4',*arguments]
    entry={'stage':name,'command':command,'started_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),'started_mono_ns':time.monotonic_ns()}
    with (OUT/'commands.jsonl').open('a') as stream:stream.write(json.dumps(entry)+'\n')
    with (OUT/(name+'.log')).open('x') as log:
        result=subprocess.run(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
    entry.update(exit_code=result.returncode,ended_mono_ns=time.monotonic_ns())
    save(OUT/(name+'-receipt.json'),entry)
    if result.returncode:raise RuntimeError(f'{name} failed; all evidence retained')


def main():
    plan=CAMPAIGN/'plan.json'
    assert not (OUT/'commands.jsonl').exists(),'Do not restart this driver; inspect stage receipts and resume explicitly.'
    step('heldout-resume',['/usr/bin/python3',str(ROOT/'scripts/run_campaign.py'),'--plan',str(plan)])
    prior=json.loads((CAMPAIGN/'runs/b06-queue_building-nice/verification.json').read_text())
    first=json.loads((CAMPAIGN/'execution.jsonl').read_text().splitlines()[0])
    save(CAMPAIGN/'interruption.json',{
        'original_final_workload':'b06-queue_building-nice',
        'first_resumed_workload':first['id'],
        'prior_observation_end_ns':prior['observation_end_ns'],
        'resumed_runner_launch_ns':first['started_ns'],
        'gap_seconds':(first['started_ns']-prior['observation_end_ns'])/1e9,
        'gap_definition':'Previous workload observation end to first resumed runner launch, not exact process-exit-to-start time.',
        'limitation':'Block6 spans this pause. All30 blocks retained; possible additional within-block temporal confounding.',
    })
    step('heldout-analysis',[PY,str(ROOT/'scripts/analyze_campaign.py'),'--plan',str(plan),'--output',str(CAMPAIGN/'analysis')])
    step('report-figures',[PY,str(ROOT/'scripts/report_figures.py'),'--analysis',str(CAMPAIGN/'analysis/analysis.json'),'--output',str(CAMPAIGN/'report-figures')])
    specs=json.loads(plan.read_text())['runs']
    illustrated=next(spec for spec in specs if spec['block']==1 and spec['regime']=='queue_building' and spec['mode']=='full')
    step('pipeline-trace',[PY,str(ROOT/'scripts/plot_pipeline_trace.py'),'--run',str(CAMPAIGN/'runs'/illustrated['id']),'--output',str(CAMPAIGN/'pipeline-trace')])
    save(OUT/'verification.json',{'passed':True,'plan_sha256':hashlib.sha256(plan.read_bytes()).hexdigest(),
        'completed_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime()),
        'limit':'Analysis artifacts generated; human/agent interpretation and final deliverable review still required.'})


if __name__=='__main__':main()
