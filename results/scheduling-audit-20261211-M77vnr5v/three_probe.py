"""Three active workers, above the 50% maximum exercised by the standard step test."""
import subprocess
from pathlib import Path
out=Path(__file__).resolve().parent
repo=out.parents[1]
# A handling request 3, B handling request 2 and C handling request 1.
# All three overlap during the first burst after static-policy qualification.
for tag,weights in [('three-favor-a','2100,450,450'),('three-favor-b','450,2100,450')]:
    path=out/tag
    subprocess.run(['sudo','-n','/usr/bin/python3',str(repo/'scripts/run_pipeline.py'),
                    '--manifest',str(out/'three-workers.csv'),'--output',str(path),
                    '--mode','static','--static',weights,'--diagnostics','--timeout','60'],check=True)
    subprocess.run(['/usr/bin/python3',str(repo/'scripts/analyze_integration.py'),
                    '--run',str(path),'--output',str(path/'integration.json')],check=True)
