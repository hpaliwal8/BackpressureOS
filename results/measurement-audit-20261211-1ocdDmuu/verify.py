"""Check the audit's archived trials, cross-check the diagnostic counts and hash the evidence."""
import ast
import csv
import hashlib
import json
from pathlib import Path
import re
import sys

OUT=Path(__file__).resolve().parent
ROOT=OUT.parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from analyze_pipeline import analyze
from analyze_integration import analyze_run


def read(p):
    return json.loads(p.read_text())


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    original=OUT.parent/'vm-reevaluation-20261210-RpyVrITt/evaluation'
    followup=OUT.parent/'observer-lock-20261211-NjdYWwrd'
    totals={}
    for study,count in (('december',630),('observer',120)):
        with (OUT/(study+'.csv')).open() as f: rows=list(csv.DictReader(f))
        with (OUT/(study+'-weights.csv')).open() as f: weights=list(csv.DictReader(f))
        assert len(rows)==count and all(int(r['windows'])==5 for r in rows)
        assert all(int(r['out_of_bounds_components'])==0 for r in weights)
        totals[study]={'runs':count,'windows':sum(int(r['windows']) for r in rows),
                       'adaptive_runs':len(weights),'healthy_weight_vectors':sum(int(r['healthy_ticks']) for r in weights),
                       'empty_overdue_runs':sum(int(r['empty_over_20ms'])>0 for r in rows),
                       'empty_overdue_scored_runs':sum(int(r['empty_over_20ms_in_scored_windows'])>0 for r in rows)}
    trace=original/'manifests/block-23-contended.csv'
    manifest=OUT.parent/'startup-policy-recheck-20261210-LIXmESY6/bpf-full/manifest.csv'
    probes={}
    for name in ('broadcast','targeted','writes'):
        p=OUT/name
        data=analyze(manifest if name=='writes' else trace,p/'requests.arrivals.csv',p/'requests.completions.csv')
        assert data['status']=='complete'
        probes[name]={'completed':data['secondary']['completed_requests']}
        if name!='writes':
            match=re.search(r'input_wait_returns=(\[[^\]]+\]) empty_open_returns=(\[[^\]]+\])',(p/'benchmark.log').read_text())
            probes[name].update(input_wait_returns=ast.literal_eval(match[1]),empty_open_returns=ast.literal_eval(match[2]))
    assert sum(probes['broadcast']['empty_open_returns'])==1890 and sum(probes['targeted']['empty_open_returns'])==0
    current=OUT/'kernel-105'
    receipt=read(current/'verification.json')
    assert receipt['cleanup_passed'] and receipt['remaining_pins']==[] and receipt['after']['state']=='disabled'
    assert json.loads(json.dumps(analyze_run(current)))==read(current/'integration.json')
    binaries=read(current/'binary-sha256.json')
    assert binaries==read(followup/'campaign/plan.json')['binary_sha256']
    assert all(v==read(original/'plan.json')['binary_sha256'][k] for k,v in binaries.items() if 'bpos-benchmark' not in k)
    code=('crates/bpos-benchmark/src/main.rs','crates/bpos-controller/src/main.rs','crates/bpos-policy/src/lib.rs',
          'crates/bpos-ipc/src/lib.rs','bpf/scx_bpos.bpf.c','scripts/analyze_integration.py','scripts/analyze_campaign.py')
    for fragment in re.findall(r'\]\(([^)]+)\)',(OUT/'summary.md').read_text()):
        if fragment!='verification.json': assert (OUT/fragment).is_file(),fragment
    hashes={str(p.relative_to(OUT)):sha(p) for p in sorted(OUT.rglob('*'))
            if p.is_file() and '__pycache__' not in p.parts and p!=OUT/'verification.json'}
    results={'replay':totals,'diagnostics':probes,'kernel_check':{'passed':True,'binary_sha256':binaries,
             'kernel_source_package':'linux-source-7.0.0 7.0.0-44.44',
             'matching_kernel_sched_ext_c_sha256':'d7532f2c9b47b4458dfcb852a3a1b657b74d0c81f179385cb256b8b06d1c352b'},
             'input_plans_sha256':{'december':sha(original/'plan.json'),'observer':sha(followup/'campaign/plan.json')},
             'reviewed_source_sha256':{k:sha(ROOT/k) for k in code},'evidence_sha256':hashes}
    (OUT/'verification.json').write_text(json.dumps(results,indent=2)+'\n')
    print(totals,probes)


if __name__=='__main__': main()
