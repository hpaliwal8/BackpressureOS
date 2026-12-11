"""Launch the frozen study serially; the finite pipeline runner handles attachment."""
import csv
import datetime
import json
import os
from pathlib import Path
import subprocess
import threading
import time

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]


def guest_load(stop):
    with (OUT / 'guest-load.csv').open('x', buffering=1) as stream:
        writer = csv.writer(stream)
        writer.writerow(['utc', 'monotonic_ns', 'load1', 'load5', 'load15'])
        while True:
            writer.writerow([datetime.datetime.now(datetime.UTC).isoformat(), time.monotonic_ns(), *os.getloadavg()])
            if stop.wait(30):
                break


def main():
    if os.geteuid() == 0 or not json.loads((OUT / 'correctness/verification.json').read_text())['passed']:
        raise RuntimeError('run as workspace owner after the correctness gate')
    os.sched_setaffinity(0, {4})
    stop = threading.Event()
    observer = threading.Thread(target=guest_load, args=(stop,))
    with (OUT / 'run.log').open('x') as log:
        observer.start()
        try:
            subprocess.run(['/usr/bin/python3', str(ROOT / 'scripts/run_campaign.py'),
                            '--plan', str(OUT / 'campaign/plan.json')],
                           cwd=ROOT, stdin=subprocess.DEVNULL,
                           stdout=log, stderr=subprocess.STDOUT, check=True)
        finally:
            stop.set()
            observer.join()


if __name__ == '__main__':
    main()
