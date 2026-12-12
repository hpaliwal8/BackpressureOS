"""Read the first worker's Linux context-switch counters during two finite runs."""
import csv
from pathlib import Path
import os
import time

out = Path(__file__).resolve().parent
os.sched_setaffinity(0, {4})
for name in ('quiet-probe-scx','quiet-probe-linux'):
    samples = []
    run = out/name
    deadline = time.monotonic() + 90
    tid = None
    while time.monotonic() < deadline:
        if tid is None:
            try:
                with (run/'requests.observations.csv').open() as stream:
                    tid = next((int(r['tid']) for r in csv.DictReader(stream)
                                if r.get('stage') == '0' and int(r.get('tid') or 0)), None)
            except FileNotFoundError:
                pass
        if tid is not None:
            try:
                before = time.monotonic_ns()
                stat = Path('/proc',str(tid),'status').read_text().splitlines()
                counters = {line.split(':',1)[0]:line.split(':',1)[1].strip() for line in stat}
                samples.append((before,time.monotonic_ns(),tid,int(counters['voluntary_ctxt_switches']),
                                int(counters['nonvoluntary_ctxt_switches'])))
            except FileNotFoundError:
                if samples:
                    break
        time.sleep(.04)
    with (out/(name+'-switches.csv')).open('x') as stream:
        writer = csv.writer(stream)
        writer.writerow(['begin_ns','end_ns','tid','voluntary','involuntary'])
        writer.writerows(samples)
    print(name, tid, len(samples), flush=True)
