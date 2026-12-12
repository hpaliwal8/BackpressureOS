"""Finite two-worker experiments using the existing statically weighted evaluator."""
from pathlib import Path
import subprocess
out = Path(__file__).resolve().parent
repo = out.parents[1]
# ID 0 qualifies the static policy. After idle, A processing ID 2 overlaps B
# processing ID 1. C has no burst job to process until B finishes ID 1.
# Analyze that overlap in every trial, trimming 50 ms at each end.
for tag, weights in [('favor-a','2000,500,500'), ('favor-b','500,2000,500'), ('equal','1000,1000,1000')]:
    trial = out/tag
    subprocess.run(['sudo','-n','/usr/bin/python3',str(repo/'scripts/run_pipeline.py'),
                    '--manifest',str(out/'two-workers.csv'),'--output',str(trial),
                    '--mode','static','--static',weights,'--diagnostics','--timeout','60'],check=True)
    subprocess.run(['/usr/bin/python3',str(repo/'scripts/analyze_integration.py'),
                    '--run',str(trial),'--output',str(trial/'integration.json')],check=True)
