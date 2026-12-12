"""Compare callback elapsed time to uncensored Linux slice decrements."""
import csv
import json
from pathlib import Path
import statistics as st

OUT = Path(__file__).resolve().parent
prior = OUT.parent/'observer-lock-20261211-NjdYWwrd'
results = {}
for run in (OUT/'kernel-105',prior/'kernel-check-inside',prior/'kernel-check-outside'):
    report=json.loads((run/'integration.json').read_text())
    assert report['full_integration_verified']
    first=report['completion']['replay_start_ns']
    last=first+report['completion']['secondary']['drained_elapsed_ns']
    with (run/'weights.csv').open() as stream:
        healthy={int(r['epoch']) for r in csv.DictReader(stream) if r['health']=='healthy'}
    samples=[]
    n=0
    with (run/'kernel.csv').open() as stream:
        for r in csv.DictReader(stream):
            start,stop,grant,left=map(int,(r['start_ns'],r['stop_ns'],r['slice_ns'],r['remaining_slice_ns']))
            if int(r['epoch']) not in healthy or r['reason']!='0' or not first<=start<=stop<=last:
                continue
            n+=1
            if 0<left<grant:
                # update_curr_scx decrements by min(remaining slice, delta_exec).
                # With time left and positive consumption the decrement is uncapped.
                samples.append((stop-start, grant-left, r['stage']))
    wall=sum(x[0] for x in samples)
    consumed=sum(x[1] for x in samples)
    results[run.name]={
        'valid_healthy_work_interval_events':n,'partial_slices_with_positive_decrement':len(samples),
        'callback_elapsed_ms':wall/1e6,'kernel_slice_consumed_ms':consumed/1e6,
        'callback_minus_consumed_percent':100*(wall/consumed-1),
        'median_linux_minus_callback_us':st.median((c-w)/1000 for w,c,_ in samples),
        'per_stage_callback_minus_consumed_percent': [
            100*(sum(w for w,c,i in samples if i==s)/sum(c for w,c,i in samples if i==s)-1)
            for s in '012'],
    }
    phases=report['service']['by_arrival_phase']
    results[run.name]['all_event_elapsed_vs_interpolated_worker_cpu_percent_by_stage']=[
        100*(sum(p['kernel_elapsed_runtime_ns'][i] for p in phases) /
             sum(p['cpu_service_ns'][i] for p in phases)-1)
        for i in range(3)]
(OUT/'accounting.json').write_text(json.dumps(results,indent=2)+'\n')
print(json.dumps(results['kernel-105']))
