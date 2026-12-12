"""Apply the project's independent /proc CPU bounds to each corrected diagnostic."""
import importlib.util
import json
from pathlib import Path

out = Path(__file__).resolve().parent
previous = out.parent / 'evaluation-fixes-20261211-ogFQkz2k/check_cpu_accounting.py'
spec = importlib.util.spec_from_file_location('accounting', previous)
accounting = importlib.util.module_from_spec(spec)
spec.loader.exec_module(accounting)
summary = {}
for name in ('full-105','favor-a-repeat','favor-b-repeat','equal','three-favor-a','three-favor-b'):
    path = out.parent / 'dispatch-fixes-20261211-MxuCIX4d' / name
    events = list(map(accounting.integers, accounting.rows(path, 'kernel.csv')))
    observations = list(map(accounting.integers, accounting.rows(path, 'requests.observations.csv')))
    epochs = {int(r['epoch']) for r in accounting.rows(path, 'weights.csv') if r['health'] == 'healthy'}
    start = min(int(r['intended_ns']) for r in accounting.rows(path, 'requests.arrivals.csv'))
    end = max(int(r['finished_ns']) for r in accounting.rows(path, 'requests.completions.csv'))
    summary[name] = [
        accounting.stage_check([e for e in events if e['stage'] == stage],
                               [r for r in observations if r['stage'] == stage],
                               epochs, start, end)['active_observer_samples'] for stage in range(3)
    ]
print(json.dumps(summary, indent=2))
