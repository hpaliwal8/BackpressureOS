#!/usr/bin/env python3
import hashlib,json,os,subprocess,sys
from pathlib import Path
ROOT=Path('/home/vboxuser/BackpressureOS')
sys.path.insert(0,str(ROOT/'scripts'))
from analyze_integration import analyze_run
out=Path(__file__).resolve().parent
manifest=ROOT/'results/m3/pilot-002/manifests/queue_building.csv'
rows=[]
for mode in ['full','linux','equal','static','cost','frozen','nice']:
 rows.append({'id':mode,'mode':mode,'fault':False})
for mode in ['nice','full']:rows.append({'id':'fault-'+mode,'mode':mode,'fault':True})
plan={'manifest':str(manifest),'manifest_sha256':hashlib.sha256(manifest.read_bytes()).hexdigest(),'runs':rows,'static':'750,1000,1250','frozen':'1,1,1.5','purpose':'Integration and lifetime checks; not held-out performance comparison'}
with (out/'plan.json').open('x') as f:json.dump(plan,f,indent=2)
results=[]
for spec in rows:
 run=out/spec['id']
 cmd=['sudo','-n','/usr/bin/python3',str(ROOT/'scripts/run_pipeline.py'),'--manifest',str(manifest),'--output',str(run),'--mode',spec['mode'],'--static',plan['static'],'--frozen',plan['frozen'],'--diagnostics']
 if spec['fault']:cmd+=['--kill-controller-after-ms','2500']
 print('starting',spec['id'],flush=True)
 p=subprocess.run(cmd,cwd=ROOT,preexec_fn=lambda:os.sched_setaffinity(0,{0,1}),timeout=120)
 receipt=json.loads((run/'verification.json').read_text())
 if not spec['fault']:
  analysis=analyze_run(run)
  (run/'integration.json').write_text(json.dumps(analysis,indent=2)+'\n')
  passed=p.returncode==0 and analysis['full_integration_verified']
 else:
  a=json.loads((run/'analysis.json').read_text())
  passed=(p.returncode==1 and 'controller exited before' in receipt['error'] and receipt['controller_exit']==-9 and receipt['benchmark_exit'] is not None and receipt['after']['state']=='disabled' and not receipt['remaining_pins'] and not any(receipt['forced_'+x+'_kill'] for x in ['benchmark','controller','loader']) and a['status']=='incomplete' and a['primary'] is None)
  (run/'fault-verification.json').write_text(json.dumps({'passed':passed,'expected_failed_run':True,'no_performance_claim':True},indent=2)+'\n')
 results.append({'id':spec['id'],'passed':passed,'receipt_sha256':hashlib.sha256((run/'verification.json').read_bytes()).hexdigest()})
 (out/'verification.json').write_text(json.dumps({'passed':len(results)==len(rows) and all(r['passed'] for r in results),'runs':results},indent=2)+'\n')
 print(spec['id'],'passed',passed,flush=True)
 if not passed:raise SystemExit(1)
