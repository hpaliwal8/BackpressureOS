#!/usr/bin/env python3
"""Saved serial workflow, run only after calibration003 completes successfully."""
import json,os,shutil,subprocess,sys,time
from pathlib import Path
ROOT=Path('/home/vboxuser/BackpressureOS');base=Path(__file__).resolve().parent
os.chdir(ROOT)
def call(argv,label,timeout=15000,cpu=None):
 with (base/'commands.jsonl').open('a') as f:f.write(json.dumps({'label':label,'argv':argv,'time_ns':time.monotonic_ns()})+'\n')
 print('stage',label,flush=True)
 with (base/(label+'.log')).open('x') as log:
  p=subprocess.run(argv,stdout=log,stderr=subprocess.STDOUT,timeout=timeout,
                   preexec_fn=(lambda:os.sched_setaffinity(0,{cpu})) if cpu is not None else None)
 if p.returncode:raise RuntimeError(f'{label} failed; see preserved log')
for path,field in [('results/m3/correctness-004/verification.json','suite_gate_passed'),('results/m3/pilot-002/verification.json','suite_gate_passed'),('results/current-backend-001/publication/verification.json','passed'),('results/current-backend-001/steps/verification.json','passed'),('results/m4-integration-002/verification.json','passed'),('results/m4-calibration-003/campaign-status.json','complete')]:
 if not json.loads(Path(path).read_text()).get(field):raise RuntimeError('prerequisite gate failed: '+path)
constants='results/m4-calibration-003/selected-constants.json'
call(['python3','scripts/select_calibration.py','--plan','results/m4-calibration-003/plan.json','--output',constants],'select-constants',60,4)
call(['python3','results/m5-overhead-001/driver.py'],'overhead-runs',1500)
call(['python3','scripts/analyze_overhead.py','--runs','results/m5-overhead-001','--output','results/m5-overhead-001/analysis'],'overhead-analysis',120,4)
call(['python3','scripts/prepare_campaign.py','--role','pilot','--blocks','3','--constants',constants,'--output','results/m5-variance-pilot-001'],'prepare-pilot',60,4)
call(['python3','scripts/run_campaign.py','--plan','results/m5-variance-pilot-001/plan.json'],'variance-pilot',2400)
decision='results/m5-variance-pilot-001/repetition-plan.json'
call(['python3','scripts/plan_repetitions.py','--plan','results/m5-variance-pilot-001/plan.json','--output',decision],'choose-repetitions',60,4)
n=json.loads(Path(decision).read_text())['blocks_per_regime']
call(['python3','scripts/prepare_campaign.py','--role','evaluation','--blocks',str(n),'--constants',constants,'--output','results/m5-evaluation-001'],'prepare-evaluation',120,4)
shutil.copyfile(decision,'results/m5-evaluation-001/repetition-plan.json')
call(['python3','scripts/run_campaign.py','--plan','results/m5-evaluation-001/plan.json'],'held-out-evaluation',15000)
call(['/tmp/bpos-analysis-venv/bin/python','scripts/analyze_campaign.py','--plan','results/m5-evaluation-001/plan.json','--output','results/m5-evaluation-001/analysis'],'held-out-analysis',300,4)
call(['/tmp/bpos-analysis-venv/bin/python','scripts/report_figures.py','--analysis','results/m5-evaluation-001/analysis/analysis.json','--output','results/m5-evaluation-001/report-figures'],'report-figures',120,4)
(base/'verification.json').write_text(json.dumps({'passed':True,'blocks_per_regime':n,'completed_utc':time.strftime('%Y-%m-%dT%H:%M:%SZ',time.gmtime())},indent=2)+'\n')
print('all study stages complete',flush=True)
