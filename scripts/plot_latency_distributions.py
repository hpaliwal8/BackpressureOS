#!/usr/bin/env python3
"""Export whole-run-weighted latency CDFs from a complete 630-run evaluation.

Each regime uses 300 logarithmic points across its entire positive latency
support. Zero observations are retained at an additional explicit zero endpoint
and use a labeled symlog display; an all-zero regime has only that endpoint.
Missing runs, journal hashes, IDs, or completions fail the export. No requests
are independent replicates, and no confidence intervals or effects are added.
"""
import argparse
from bisect import bisect_right
from collections import defaultdict
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
import sys

import summarize_diagnostics as diagnostic_helpers
from summarize_diagnostics import IDENTITY, MODES, REGIMES, digest, read_rows, require_complete

GRID_POINTS=300
RUNS_PER_CONDITION=30
LABELS={'quiet':'Quiet','contended':'Contended','queue_building':'Queue building'}
COLORS={'linux':'#777777','equal':'#000000','static':'#0072B2','cost':'#009E73',
        'frozen':'#CC79A7','full':'#D55E00','nice':'#56B4E9'}
STYLES={'linux':':','equal':'--','static':'-.','cost':'-',
        'frozen':(0,(5,2)),'full':'-','nice':(0,(1,1))}


def load_run(record,run):
    """Reconstruct every latency using exact integer journal timestamps."""
    names=('requests.arrivals.csv','requests.completions.csv')
    hashes={}
    for name in names:
        expected=record.get('input_sha256',{}).get(name)
        if not expected:
            raise ValueError(f'{record["id"]}: missing recorded hash for {name}')
        actual=digest(run/name)
        if actual!=expected:
            raise ValueError(f'{record["id"]}: changed journal {name}')
        hashes[name]=actual
    journals=[]
    for name,time_field in zip(names,('intended_ns','finished_ns')):
        values={}
        for row in read_rows(run/name):
            identifier,timestamp=int(row['id']),int(row[time_field])
            if identifier<0 or timestamp<0 or identifier in values:
                raise ValueError(f'{record["id"]}: duplicate or negative journal ID/time')
            values[identifier]=timestamp
        journals.append(values)
    arrivals,completions=journals
    if not arrivals or arrivals.keys()!=completions.keys():
        raise ValueError(f'{record["id"]}: empty or mismatched arrival/completion IDs')
    completed=record.get('secondary',{}).get('completed_requests')
    if type(completed) is not int or completed!=len(arrivals):
        raise ValueError(f'{record["id"]}: completion count differs from campaign analysis')
    latencies=sorted(completions[identifier]-intended for identifier,intended in arrivals.items())
    if latencies[0]<0:
        raise ValueError(f'{record["id"]}: negative end-to-end latency')
    canonical=''.join(f'{latency}\n' for latency in latencies).encode('ascii')
    metadata={**{key:record[key] for key in IDENTITY},'run_path':str(run),
              'completed_requests':completed,'zero_latency_requests':bisect_right(latencies,0),
              'min_latency_ns':latencies[0],'max_latency_ns':latencies[-1],
              'sorted_latency_ns_sha256':hashlib.sha256(canonical).hexdigest(),
              'arrivals_sha256':hashes[names[0]],'completions_sha256':hashes[names[1]]}
    return latencies,metadata,hashes


def latency_grid(runs):
    """Keep exact endpoints; never percentile-trim or floor zero observations."""
    if not runs or any(not values or values[0]<0 for values in runs):
        raise ValueError('nonempty sorted nonnegative latency runs required')
    minimum=min(values[0] for values in runs)
    maximum=max(values[-1] for values in runs)
    positive=[values[bisect_right(values,0)] for values in runs if values[-1]>0]
    smallest_positive=min(positive) if positive else None
    grid=[]
    if minimum==0:grid.append((0,'zero_endpoint'))
    if smallest_positive is not None:
        if smallest_positive==maximum:
            logarithmic=[smallest_positive]*GRID_POINTS
        else:
            low,high=math.log(smallest_positive),math.log(maximum)
            logarithmic=[math.exp(low+(high-low)*index/(GRID_POINTS-1)) for index in range(GRID_POINTS)]
            logarithmic[0],logarithmic[-1]=smallest_positive,maximum
        grid.extend((value,'positive_log') for value in logarithmic)
    return grid,{'min_latency_ns':minimum,'max_latency_ns':maximum,
                 'min_positive_latency_ns':smallest_positive,
                 'positive_log_grid_points':GRID_POINTS if positive else 0,
                 'total_grid_points':len(grid),'zero_endpoint_added':minimum==0,
                 'degenerate_positive_support':smallest_positive is not None and smallest_positive==maximum,
                 'axis_scale':'linear' if not positive else 'symlog' if minimum==0 else 'log',
                 'symlog_linthresh_ms':smallest_positive/1e6 if minimum==0 and positive else None}


def cdf_rows(latencies_by_run,records):
    groups=defaultdict(list)
    for record in records:
        groups[(record['regime'],record['mode'])].append(latencies_by_run[record['id']])
    if set(groups)!={(regime,mode) for regime in REGIMES for mode in MODES}:
        raise ValueError('all 21 regime/mode conditions are required')
    if any(len(runs)!=RUNS_PER_CONDITION for runs in groups.values()):
        raise ValueError('every condition must contain exactly 30 whole runs')
    rows=[];grids={}
    for regime in REGIMES:
        grid,description=latency_grid([values for mode in MODES for values in groups[(regime,mode)]])
        grids[regime]=description
        for mode in MODES:
            runs=groups[(regime,mode)]
            for index,(threshold,kind) in enumerate(grid):
                values=[bisect_right(run,threshold)/len(run) for run in runs]
                rows.append({'regime':regime,'mode':mode,'grid_index':index,
                             'latency_ns':threshold,'latency_ms':threshold/1e6,'grid_point_kind':kind,
                             'n_runs':len(runs),'mean_per_run_cdf':statistics.mean(values),
                             'between_run_cdf_sd':statistics.stdev(values),
                             'min_run_cdf':min(values),'max_run_cdf':max(values)})
    return rows,grids


def render(rows,grids,output,test_label=None):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    plt.rcParams.update({'font.size':8,'axes.titlesize':9,'axes.labelsize':8,
                         'xtick.labelsize':8,'ytick.labelsize':8,'legend.fontsize':8,
                         'pdf.fonttype':42,'ps.fonttype':42})
    fig,axes=plt.subplots(1,3,figsize=(7.2,3.35),sharey=True)
    for axis,regime in zip(axes,REGIMES):
        description=grids[regime]
        scale=description['axis_scale']
        axis.set_xscale(scale,**({'linthresh':description['symlog_linthresh_ms']} if scale=='symlog' else {}))
        for mode in MODES:
            selected=[row for row in rows if row['regime']==regime and row['mode']==mode]
            axis.plot([row['latency_ms'] for row in selected],
                      [row['mean_per_run_cdf'] for row in selected],
                      label=mode.capitalize(),color=COLORS[mode],linestyle=STYLES[mode],
                      linewidth=1.5 if mode=='full' else 1.1,
                      marker='o' if description['total_grid_points']==1 else None,markersize=3)
        lower,upper=description['min_latency_ns']/1e6,description['max_latency_ns']/1e6
        if lower==upper:
            axis.set_xlim((lower/1.2,upper*1.2) if lower else (-.01,.01))
            if not lower:axis.set_xticks([0])
        else:axis.set_xlim(lower,upper)
        axis.set_ylim(0,1.02)
        axis.set_title(LABELS[regime])
        axis.set_xlabel('Latency (ms)\n'+('log scale' if scale=='log' else 'symlog: zero retained' if scale=='symlog' else 'all observations zero'))
        axis.grid(True,alpha=.2)
    axes[0].set_ylabel('Mean per-run empirical CDF')
    handles,labels=axes[0].get_legend_handles_labels()
    fig.legend(handles,labels,loc='lower center',bbox_to_anchor=(.5,.065),ncol=7,
               frameon=False,columnspacing=1.0,handlelength=2.0)
    fig.suptitle(test_label or 'End-to-end latency distributions (VM)',fontsize=10,y=.98)
    fig.text(.5,.015,'30 whole runs per mode; descriptive curves; independent latency axes',ha='center',fontsize=8)
    fig.subplots_adjust(left=.085,right=.99,bottom=.29,top=.85,wspace=.21)
    fig.savefig(output/'latency-cdfs.pdf',metadata={'Creator':'BackpressureOS latency distribution exporter',
                                                 'CreationDate':None,'ModDate':None})
    fig.savefig(output/'latency-cdfs.png',dpi=200)
    plt.close(fig)
    return {'matplotlib_version':matplotlib.__version__,'canvas_inches':[7.2,3.35],
            'minimum_font_points':8}


def write_csv(path,rows):
    with path.open('x',newline='') as stream:
        writer=csv.DictWriter(stream,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)


def export(analysis_path,plan_path,output):
    analysis_path,plan_path,output=Path(analysis_path),Path(plan_path),Path(output)
    source=json.loads(analysis_path.read_text());plan=json.loads(plan_path.read_text())
    require_complete(source,plan)
    if digest(plan_path)!=source.get('plan_sha256'):
        raise ValueError('plan hash differs from completed analysis')
    if output.exists():raise FileExistsError(output)
    latencies={};run_rows=[];input_hashes={}
    for spec,record in zip(plan['runs'],source['runs']):
        run=(plan_path.parent/'runs'/spec['id']).resolve()
        if Path(record['run_path']).resolve()!=run:
            raise ValueError('run path differs from exact planned run')
        values,metadata,hashes=load_run(record,run)
        latencies[record['id']]=values;run_rows.append(metadata);input_hashes[record['id']]=hashes
    rows,grids=cdf_rows(latencies,source['runs'])
    output.mkdir(parents=True,exist_ok=False)
    write_csv(output/'latency-cdf-grid.csv',rows)
    write_csv(output/'latency-runs.csv',run_rows)
    plot_metadata=render(rows,grids,output)
    provenance={'analysis_path':str(analysis_path.resolve()),'analysis_sha256':digest(analysis_path),
                'plan_path':str(plan_path.resolve()),'plan_sha256':digest(plan_path),
                'run_journal_sha256':input_hashes,
                'exporter_source_sha256':digest(Path(__file__)),
                'shared_helper_source_sha256':digest(Path(diagnostic_helpers.__file__)),
                'source_analysis_code_sha256':source.get('analysis_source_sha256',{})}
    with (output/'input-hashes.json').open('x') as stream:
        json.dump(provenance,stream,indent=2,allow_nan=False);stream.write('\n')
    metadata={'schema':'bpos-latency-distributions-v1','included_runs':len(run_rows),
              'runs_per_condition':RUNS_PER_CONDITION,'grid_by_regime':grids,
              'run_order':[record['id'] for record in source['runs']],
              'zero_latency_requests':sum(row['zero_latency_requests'] for row in run_rows),
              'missing_runs':[],'excluded_requests':0,'source_analysis_amendment':source.get('analysis_amendment'),
              'methods':[
                  'Latency is exact integer finished_ns minus intended_ns, matched by request ID. All planned requests and runs are retained; journals must match the completed campaign analysis hashes and completion count.',
                  'At each threshold, calculate each run\'s empirical CDF then average all 30 run CDFs with equal weight 1/30. Requests are not independent experimental replicates and are not pooled across runs.',
                  'CSV SD is sample standard deviation among 30 whole-run CDF values. Minimum/maximum are between-run descriptive ranges. No confidence interval, new hypothesis test, treatment effect or bootstrap is computed.',
                  'Each regime has 300 logarithmic thresholds from its smallest positive latency to its largest observed latency, across all seven modes and all blocks. Exact endpoints are retained; there is no percentile trimming or outlier removal.',
                  'Zeros are never floored or omitted: they have an additional zero endpoint, remain in every CDF denominator, and use a labeled symlog axis. An all-zero regime has only the zero endpoint and a linear display. Constant positive support uses 300 repeated equal thresholds.',
                  'Missing or empty runs, duplicate or unmatched IDs, hash/count mismatch, and negative latency abort the export; no complete-case estimate or invented zero value is substituted.',
                  'Lines connect CDF evaluations on the recorded grid; intermediate values are a visual approximation. Regimes have independent latency axes. Raw journals and per-run exact support/count/hash metadata retain every tail observation.',
                  'The per-run sorted-latency hash is SHA-256 of ascending integer latency_ns values encoded as ASCII decimal lines, each ending in a newline. Raw journal hashes preserve request identity and ordering.',
              ],'caption':'VM measurements: mean empirical latency CDF across 30 whole runs per condition. Seven modes, full observed support, independent regime axes; descriptive curves without confidence intervals.',
              'python':sys.version,**plot_metadata,
              'artifact_sha256':{path.name:digest(path) for path in output.iterdir() if path.is_file()}}
    with (output/'distributions.json').open('x') as stream:
        json.dump(metadata,stream,indent=2,allow_nan=False);stream.write('\n')
    return metadata


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--analysis',required=True,type=Path)
    parser.add_argument('--plan',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args();metadata=export(args.analysis,args.plan,args.output)
    print(json.dumps({'output':str(args.output),'included_runs':metadata['included_runs'],
                      'zero_latency_requests':metadata['zero_latency_requests']}))


if __name__=='__main__':main()
