#!/usr/bin/env python3
"""Plot one saved pipeline diagnostic, without running workloads or selecting winners.

Example (use an available matplotlib environment):
  python scripts/plot_pipeline_trace.py --run results/m4-integration-002/full \
      --output /tmp/NEW-TRACE --label 'Integration diagnostic (not held out)'

For the final illustration, preselect the first held-out block's full
queue_building run. This exporter never searches outcomes to choose a run.
"""
import argparse
from bisect import bisect_right
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path
import sys

from analyze_integration import frames_from_rows, read_rows, stage_event_matches

BIN_NS = 200_000_000
STAGES = ('A','B','C')
COLORS = ('#236b93','#c66b22','#26836b')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def interpolate(times, values, timestamp):
    """Interpolate adjacent healthy samples; never extrapolate or bridge >200ms."""
    index = bisect_right(times,timestamp)-1
    if index < 0:
        return None
    if times[index] == timestamp:
        return values[index]
    if index+1 == len(times):
        return None
    if (values[index] is None or values[index+1] is None
            or times[index+1]-times[index] > BIN_NS):
        return None
    return values[index]+(values[index+1]-values[index])*(timestamp-times[index])/(times[index+1]-times[index])


def build_data(run):
    inputs = ['verification.json','requests.arrivals.csv','requests.completions.csv',
              'requests.observations.csv','weights.csv',
              *[f'requests.stage-{stage}.csv' for stage in range(3)]]
    receipt = json.loads((run/'verification.json').read_text())
    arrivals = read_rows(run/'requests.arrivals.csv')
    completions = read_rows(run/'requests.completions.csv')
    observations = read_rows(run/'requests.observations.csv')
    controls = read_rows(run/'weights.csv')
    if not arrivals or not completions or not controls:
        raise ValueError('nonempty arrival, completion, and controller traces required')
    origin = min(int(row['intended_ns']) for row in arrivals)
    end = max(int(row['finished_ns']) for row in completions)
    if end <= origin:
        raise ValueError('no positive observed completion interval')
    frames = frames_from_rows(observations)
    if len(frames)<2 or len({run_id for run_id,_,_ in frames})!=1:
        raise ValueError('one run generation and at least two observation frames required')
    times = [timestamp for _,timestamp,_ in frames]
    if any(b<=a for a,b in zip(times,times[1:])):
        raise ValueError('observation times must strictly increase')
    healthy = [all(int(row['healthy'])==1 for row in frame.values()) for _,_,frame in frames]
    cpu = []
    for stage in range(3):
        counts = [int(frame[stage]['cpu_ns']) for _,_,frame in frames]
        if any(b<a for a,b in zip(counts,counts[1:])):
            raise ValueError(f'non-monotonic stage {stage} schedstat CPU accounting')
        cpu.append([value if valid else None for value,valid in zip(counts,healthy)])
    runnable = [sum(int(row['os_state'])==ord('R') and int(row['worker_state']) not in (0,4)
                    for row in frame.values()) for _,_,frame in frames]
    bins = []
    for start in range(origin,end,BIN_NS):
        stop = min(start+BIN_NS,end)
        values = []
        for stage in range(3):
            low,high = interpolate(times,cpu[stage],start),interpolate(times,cpu[stage],stop)
            # Even valid endpoints cannot hide unhealthy or long gaps inside a bin.
            first = max(0,bisect_right(times,start)-1)
            last = min(len(times)-1,bisect_right(times,stop))
            covered = all(healthy[i] and healthy[i+1] and times[i+1]-times[i]<=BIN_NS
                          for i in range(first,last) if times[i]<stop and times[i+1]>start)
            values.append(100*(high-low)/(stop-start) if covered and low is not None and high is not None else None)
        coverage = concurrent = 0
        for index in range(max(0,bisect_right(times,start)-1),len(times)-1):
            if times[index]>=stop:
                break
            if not healthy[index]:
                continue
            duration = max(0,min(stop,times[index+1],times[index]+BIN_NS)-max(start,times[index]))
            coverage += duration
            if runnable[index]>=2:
                concurrent += duration
        bins.append({'start_ns':start,'end_ns':stop,'start_s':(start-origin)/1e9,
                     'end_s':(stop-origin)/1e9,'cpu_service_percent_one_cpu':values,
                     'runnable_observation_coverage_fraction':coverage/(stop-start),
                     'sampled_two_or_more_runnable_fraction':concurrent/coverage if coverage==stop-start else None})
    phases = {}
    finished = {int(row['id']):int(row['finished_ns']) for row in completions}
    for row in arrivals:
        phase = int(row['phase'])
        phases.setdefault(phase,row)
    lags = []
    for stage in range(3):
        events = read_rows(run/f'requests.stage-{stage}.csv')
        if [int(row['phase']) for row in events] != list(phases):
            raise ValueError('incomplete or out-of-order stage cohort sequence')
        for row in events:
            phase,observed = int(row['phase']),int(row['observed_ns'])
            offered = phases[phase]
            if not stage_event_matches(row,stage,offered,finished):
                raise ValueError('stage transition does not match first intended request of its phase')
            intended = int(offered['intended_ns'])
            lags.append({'stage':STAGES[stage],'phase':phase,'first_request_id':int(row['id']),
                         'intended_ns':intended,'observed_ns':observed,
                         'offered_s':(intended-origin)/1e9,
                         'observed_s':(observed-origin)/1e9,
                         'lag_ms':(observed-intended)/1e6})
    if not lags:
        raise ValueError('no recorded stage-local cohort observations')
    return {'receipt':receipt,'origin_ns':origin,'end_ns':end,'frames':frames,
            'healthy':healthy,'controls':controls,'bins':bins,
            'phases':[{'phase':phase,'first_request_id':int(row['id']),'intended_ns':int(row['intended_ns'])}
                      for phase,row in phases.items()],
            'stage_cohort_lags':lags,'input_sha256':{name:digest(run/name) for name in inputs}}


def render(data,label):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch
    from matplotlib.ticker import MaxNLocator

    plt.rcParams.update({'font.size':8,'font.family':'DejaVu Sans','axes.labelsize':8,
                         'xtick.labelsize':8,'ytick.labelsize':8,'legend.fontsize':8,
                         'axes.spines.top':False,'axes.spines.right':False,'pdf.fonttype':42})
    figure,axes = plt.subplots(4,1,figsize=(7,6.4),sharex=True,
                               gridspec_kw={'height_ratios':[1.05,1.05,1.05,.8]})
    figure.subplots_adjust(left=.125,right=.98,bottom=.18,top=.89,hspace=.31)
    origin,end = data['origin_ns'],data['end_ns']
    relative = lambda timestamp:(timestamp-origin)/1e9
    controls = data['controls']
    qualified = [row['health']=='healthy' and int(row['backend_ok'])==1 for row in controls]
    control_times = [int(row['time_ns']) for row in controls]
    for stage,color in enumerate(COLORS):
        axes[0].step([relative(t) for t in control_times],
                     [int(row['weight_'+'abc'[stage]]) if good else float('nan')
                      for row,good in zip(controls,qualified)],where='post',color=color,linewidth=.9)
    for index,(timestamp,good) in enumerate(zip(control_times,qualified)):
        next_time = control_times[index+1] if index+1<len(control_times) else end
        if not good and timestamp<end and next_time>origin:
            axes[0].axvspan(max(0,relative(timestamp)),min(relative(end),relative(next_time)),
                            facecolor='#d9d9d9',alpha=.7,linewidth=0)
    axes[0].set_ylabel('Requested weights\nhealthy control only')
    axes[0].yaxis.set_major_locator(MaxNLocator(nbins=3))
    capacity = int(data['receipt']['configuration']['capacity'])
    for stage,color in enumerate(COLORS):
        axes[1].step([relative(t) for _,t,_ in data['frames']],
                     [int(frame[stage]['queued']) if valid else float('nan')
                      for (_,_,frame),valid in zip(data['frames'],data['healthy'])],
                     where='post',color=color,linewidth=.9)
        for lag in data['stage_cohort_lags']:
            if lag['stage']==STAGES[stage] and lag['phase']!=data['phases'][0]['phase']:
                axes[1].scatter(lag['observed_s'],capacity+.35+stage*.3,marker='v',s=16,
                                color=color,zorder=4)
    axes[1].axhline(capacity,color='#555555',linestyle=':',linewidth=.9)
    axes[1].set_ylim(-.2,capacity+1.2)
    axes[1].set_yticks(sorted({0,capacity//2,capacity}))
    axes[1].set_ylabel(f'Queued requests\ncapacity = {capacity}')
    edges = [row['start_s'] for row in data['bins']]+[data['bins'][-1]['end_s']]
    for stage,color in enumerate(COLORS):
        values = [row['cpu_service_percent_one_cpu'][stage] for row in data['bins']]
        values = [value if value is not None else float('nan') for value in values]
        axes[2].step(edges,values+[values[-1]],where='post',color=color,linewidth=.9)
    axes[2].set_ylabel('CPU service (%)\nof one guest CPU')
    axes[2].set_ylim(bottom=0)
    axes[2].yaxis.set_major_locator(MaxNLocator(nbins=3))
    concurrent = [row['sampled_two_or_more_runnable_fraction'] for row in data['bins']]
    concurrent = [value if value is not None else float('nan') for value in concurrent]
    axes[3].step(edges,concurrent+[concurrent[-1]],where='post',color='#424c58',linewidth=1)
    axes[3].set_ylim(-.05,1.05);axes[3].set_yticks([0,.5,1])
    axes[3].set_ylabel('≥2 OS-R workers\nsampled fraction')
    axes[3].set_xlabel('Seconds after first intended arrival')
    for axis in axes:
        for phase in data['phases'][1:]:
            axis.axvline(relative(phase['intended_ns']),color='#777777',linestyle='--',linewidth=.7,alpha=.7)
        axis.grid(axis='y',linewidth=.4,alpha=.2)
        axis.set_xlim(0,relative(end))
    handles = [Line2D([0],[0],color=color,label=f'Stage {name}',linewidth=1.3)
               for name,color in zip(STAGES,COLORS)]
    handles.append(Patch(facecolor='#d9d9d9',label='Control fallback / unqualified'))
    figure.legend(handles=handles,loc='upper center',bbox_to_anchor=(.55,.955),ncol=4,frameon=False,
                   columnspacing=1.1,handlelength=1.5)
    figure.suptitle(f'{label} · mode={data["receipt"]["mode"]}',fontsize=10,y=.995)
    figure.text(.5,.085,'Dashed: offered cohort boundary. Colored ▼: stage first observes that cohort.',
                ha='center',fontsize=8)
    figure.text(.5,.052,'CPU: 200 ms bins, lagged schedstat accounting. Runnable: sampled state held between reads.',
                ha='center',fontsize=8)
    figure.text(.5,.019,'Diagnostic association only; weights are not CPU reservations. Missing coverage remains blank.',
                ha='center',fontsize=8)
    return figure,matplotlib.__version__


def export(run,output,label):
    run,output = Path(run),Path(output)
    data = build_data(run)
    output.mkdir(parents=True,exist_ok=False)
    figure,version = render(data,label)
    figure.savefig(output/'pipeline-trace.pdf')
    figure.savefig(output/'pipeline-trace.png',dpi=160)
    import matplotlib.pyplot as plt
    plt.close(figure)
    receipt = data['receipt']
    diagnostic = {'schema':'bpos-pipeline-trace-v1','run':str(run.resolve()),'label':label,
                  'mode':receipt['mode'],'source_receipt_passed':receipt.get('passed'),
                  'source_receipt_error':receipt.get('error'),'origin_ns':data['origin_ns'],
                  'end_ns':data['end_ns'],'bin_ns':BIN_NS,'bins':data['bins'],
                  'offered_phase_boundaries':data['phases'],
                  'stage_cohort_lags':data['stage_cohort_lags'],
                  'controller_health_counts':dict(Counter(row['health'] for row in data['controls'])),
                  'input_sha256':data['input_sha256'],
                  'plot_source_sha256':digest(Path(__file__)),
                  'imported_analysis_source_sha256':digest(Path(__file__).with_name('analyze_integration.py')),
                  'render_environment':{'python':sys.version,'matplotlib':version},
                  'final_illustration_selection_rule':'Predefined first held-out block, full mode, queue_building; never choose a run for a winning effect.',
                  'methods':[
                      'Time origin is the first intended arrival; the displayed interval ends at the last recorded completion.',
                      'Weight curves include healthy backend-ok controller outputs only. Unqualified/fallback/terminal intervals are gray and not drawn as healthy weights.',
                      'Queue curves use healthy producer frames. Dashed offered transitions and colored stage-local first-job markers have distinct timing.',
                      'CPU service is 100 times interpolated cumulative schedstat CPU difference divided by each bin duration; it is not normalized by total worker CPU.',
                      'CPU interpolation requires healthy adjacent frames at most 200ms apart, no intervening unhealthy/long gaps, and no extrapolation. Values are not capped at100%; short-bin accounting lag may produce excursions.',
                      'Runnable fraction uses OS R for non-startup/non-finished workers, with zero-order hold between healthy observations capped at200ms. Bins without full observation coverage are blank; this is sampled evidence, not continuous tracing.',
                      'A final shorter bin uses its actual duration. Completion timing precedes final worker log/sync cleanup; terminal accounting excludes some final cleanup CPU.',
                  ],
                  'limitations':[
                      'Illustrative VM diagnostic, not a held-out paired effect or proof of policy benefit.',
                      'Requested weights are controller output, not kernel consumption. Kernel consumption requires separate diagnostics.',
                      'Blocking and cohort demand affect service; normalized weights are not predicted CPU shares or reservations.',
                      'Kernel CPU/runnable accounting and sequential /proc sampling can lag; interpolation does not remove that limitation.',
                  ],
                  'artifact_sha256':{name:digest(output/name) for name in ('pipeline-trace.pdf','pipeline-trace.png')}}
    with (output/'diagnostic.json').open('x') as stream:
        json.dump(diagnostic,stream,indent=2,allow_nan=False);stream.write('\n')
    with (output/'stage-cohort-lags.csv').open('x',newline='') as stream:
        writer = csv.DictWriter(stream,fieldnames=list(data['stage_cohort_lags'][0]))
        writer.writeheader();writer.writerows(data['stage_cohort_lags'])
    return diagnostic


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True,help='New directory; preserve existing artifacts')
    parser.add_argument('--label',default='Saved-run diagnostic (not an effect estimate)')
    args = parser.parse_args()
    result = export(args.run,args.output,args.label)
    print(json.dumps({'output':str(args.output),'bins':len(result['bins']),
                      'cohort_observations':len(result['stage_cohort_lags']),
                      'source_receipt_passed':result['source_receipt_passed']}))
    return 0


if __name__=='__main__':
    raise SystemExit(main())
