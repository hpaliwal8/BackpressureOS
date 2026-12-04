#!/usr/bin/env python3
import hashlib,json,os,random,subprocess,sys
from pathlib import Path
ROOT=Path('/home/vboxuser/BackpressureOS');sys.path.insert(0,str(ROOT/'scripts'))
from workload_manifest import generate,write_manifest
from analyze_integration import analyze_run
base=Path(__file__).resolve().parent
runs=[];rng=random.Random(640000)
for block in range(1,4):
 path=base/f'manifest-{block}.csv'
 rows=generate(400000,rate=105,phase_seconds=3,phases=6,seed=640000+block,jitter_fraction=.1)
 write_manifest(path,rows,{'role':'overhead','seed':640000+block,'rate':105,'ops_per_ms':400000,'phases':6,'phase_seconds':3,'jitter_fraction':.1})
 for flag in rng.sample([False,True],2):
  runs.append({'id':f'pair-{block}-'+('on' if flag else 'off'),'block':block,'mode':'full','diagnostics':flag,'profile_bpf':False,'task_cpu':False,'manifest':path.name,'manifest_sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
for i,mode in enumerate(['linux','equal','full']):
 path=base/'manifest-1.csv'
 runs.append({'id':'profile-'+mode,'block':101+i,'mode':mode,'diagnostics':False,'profile_bpf':mode!='linux','task_cpu':False,'manifest':path.name,'manifest_sha256':hashlib.sha256(path.read_bytes()).hexdigest()})
plan={'runs':runs,'diagnostic_pairs':3,'frozen_before_execution':True,'comparison':'full diagnostics on-off whole-run','configuration':{'worker_cpu':1,'control_cpu':0,'capacity':8,'cadence_ms':20},'limitations':'BPF profiles include instrumentation overhead and exclude kernel scheduling outside BPF. Three event-on/off pairs are descriptive.'}
with (base/'overheadplan.json').open('x') as f:json.dump(plan,f,indent=2)
h=hashlib.sha256((base/'overheadplan.json').read_bytes()).hexdigest();(base/'overheadplan.sha256').write_text(h+'\n')
status=[]
for spec in runs:
 path=base/spec['id'];cmd=['sudo','-n','/usr/bin/python3',str(ROOT/'scripts/run_pipeline.py'),'--manifest',str(base/spec['manifest']),'--output',str(path),'--mode',spec['mode']]
 if spec['diagnostics']:cmd+=['--diagnostics']
 if spec['profile_bpf']:cmd+=['--profile-bpf']
 print('starting',spec['id'],flush=True)
 p=subprocess.run(cmd,cwd=ROOT,preexec_fn=lambda:os.sched_setaffinity(0,{0,1}),timeout=120)
 a=analyze_run(path);(path/'integration.json').write_text(json.dumps(a,indent=2)+'\n')
 status.append({'id':spec['id'],'passed':p.returncode==0 and a['passed']})
 (base/'verification.json').write_text(json.dumps({'passed':len(status)==len(runs) and all(r['passed'] for r in status),'runs':status,'plan_sha256':h},indent=2)+'\n')
 if p.returncode or not a['passed']:raise SystemExit(1)
