#!/usr/bin/env python3
"""Export compact report figures from a saved campaign analysis; no new statistics.

Use the analysis plotting environment, for example:
  /tmp/bpos-analysis-venv/bin/python scripts/report_figures.py \
      --analysis results/evaluation/ANALYSIS/analysis.json --output output/FIGURES

The output directory must be new. All estimates, intervals, counts, and secondary
summaries are copied from source fields; requests and transitions are never
pooled or resampled. Unknown or unavailable comparisons remain explicit.
"""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
import platform
import sys

REGIMES = ('quiet', 'contended', 'queue_building')
REGIME_LABELS = {'quiet':'Quiet', 'contended':'Contended', 'queue_building':'Queue building'}
MODES = ('linux', 'equal', 'static', 'cost', 'frozen', 'full', 'nice')
CONTRASTS = (
    ('H1', 'cost', 'static', 'H1 cost−static'),
    ('H2_cost', 'full', 'cost', 'H2 full−cost'),
    ('H2_frozen', 'full', 'frozen', 'H2 full−frozen'),
    ('mechanism', 'equal', 'linux', 'Equal−Linux'),
    ('H3', 'full', 'nice', 'H3 full−nice'),
)
SECONDARY = (
    ('mean_latency_ms', 'mean_of_run_mean_latency_ms'),
    ('p95_latency_ms', 'mean_of_run_p95_latency_ms'),
    ('p99_latency_ms', 'mean_of_run_p99_latency_ms'),
    ('throughput_per_s', 'mean_of_run_throughput_per_s'),
)
POINT_FIELDS = ('regime', 'hypothesis', 'label', 'treatment', 'control',
                'comparison_status', 'plot_status', 'planned_blocks', 'n_pairs',
                'mean_paired_percentage_change', 'ci95_low_percent', 'ci95_high_percent')


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def finite(value, label):
    if not isinstance(value, (int,float)) or isinstance(value,bool) or not math.isfinite(value):
        raise ValueError(f'{label} must be a finite number')
    return value


def plot_points(source):
    """Copy the fifteen expected percentage estimates without changing precision."""
    comparisons = {}
    allowed = {hypothesis for hypothesis,_,_,_ in CONTRASTS}
    for comparison in source.get('comparisons', []):
        key = (comparison['regime'],comparison['hypothesis'])
        if key[0] not in REGIMES or key[1] not in allowed:
            raise ValueError(f'unknown report comparison: {key}')
        if key in comparisons:
            raise ValueError(f'duplicate report comparison: {key}')
        comparisons[key] = comparison
    rows = []
    for regime in REGIMES:
        for hypothesis,treatment,control,label in CONTRASTS:
            comparison = comparisons.get((regime,hypothesis), {})
            if comparison and (comparison.get('treatment'),comparison.get('control')) != (treatment,control):
                raise ValueError(f'comparison direction differs: {regime}/{hypothesis}')
            row = {'regime':regime,'hypothesis':hypothesis,'label':label,
                   'treatment':treatment,'control':control,
                   'comparison_status':comparison.get('status','missing'),
                   'plot_status':'unavailable','planned_blocks':comparison.get('planned_blocks'),
                   'n_pairs':None,'mean_paired_percentage_change':None,
                   'ci95_low_percent':None,'ci95_high_percent':None}
            estimate = comparison.get('percent_estimate')
            # A blocked comparison cannot supply a plotted estimate, even if a
            # stale numeric field happens to remain in the source document.
            if row['comparison_status'] == 'complete' and estimate is not None:
                n = estimate['n_pairs']
                if type(n) is not int or n < 1:
                    raise ValueError('n_pairs must be a positive integer')
                row['n_pairs'] = n
                row['mean_paired_percentage_change'] = finite(estimate['mean_difference'],'percentage mean')
                interval = estimate.get('ci95')
                if interval is not None:
                    if not isinstance(interval,list) or len(interval) != 2:
                        raise ValueError('ci95 must contain exactly two endpoints')
                    low,high = (finite(value,'percentage interval') for value in interval)
                    if low > high:
                        raise ValueError('ci95 endpoints are reversed')
                    row['ci95_low_percent'],row['ci95_high_percent'] = low,high
                    row['plot_status'] = 'estimate_with_interval'
                else:
                    row['plot_status'] = 'estimate_without_interval'
            rows.append(row)
    return rows


def secondary_rows(source):
    """Copy run-level grouped means/SDs; a run's p95 is not a pooled p95."""
    groups = {}
    for group in source.get('groups', []):
        key = (str(group['regime']),group['mode'])
        if key[0] not in REGIMES or key[1] not in MODES:
            raise ValueError(f'unknown secondary group: {key}')
        if key in groups:
            raise ValueError(f'multiple configurations in evaluation group: {key}')
        groups[key] = group
    rows = []
    for regime in REGIMES:
        for mode in MODES:
            group = groups.get((regime,mode), {})
            row = {'regime':regime,'mode':mode,'planned_runs':group.get('planned_runs'),
                   'all_usable':group.get('all_usable',False),
                   'status':'available' if group.get('all_usable') and group.get('metrics') else 'unavailable'}
            metrics = group.get('metrics') if row['status']=='available' else {}
            for field,mean_label in SECONDARY:
                values = metrics.get(field, {})
                row[field+'_n'] = values.get('n')
                row[mean_label] = values.get('mean')
                row[field+'_between_run_sd'] = values.get('sample_sd')
                for value in (row[mean_label],row[field+'_between_run_sd']):
                    if value is not None:
                        finite(value,field)
            rows.append(row)
    return rows


def write_csv(path, rows, fields=None):
    with path.open('x',newline='') as stream:
        writer = csv.DictWriter(stream,fieldnames=fields or list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def draw(points, source):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.ticker import FuncFormatter, MaxNLocator

    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':8,
                         'axes.labelsize':8,'xtick.labelsize':8,'ytick.labelsize':8,
                         'axes.spines.top':False,'axes.spines.right':False,
                         'pdf.fonttype':42,'ps.fonttype':42,'savefig.dpi':160})
    figure,axes = plt.subplots(1,3,figsize=(7,3.2),sharey=True)
    figure.subplots_adjust(left=.195,right=.985,bottom=.27,top=.82,wspace=.26)
    for axis,regime in zip(axes,REGIMES):
        rows = [row for row in points if row['regime']==regime]
        values = [0.0]
        for index,row in enumerate(rows):
            mean = row['mean_paired_percentage_change']
            low,high = row['ci95_low_percent'],row['ci95_high_percent']
            if mean is None:
                axis.text(.5,index,'Unavailable',ha='center',va='center',fontsize=8,
                          color='#8b3932',transform=axis.get_yaxis_transform())
                continue
            values.append(mean)
            if low is not None:
                values.extend((low,high))
                axis.plot([low,high],[index,index],color='#235f82',linewidth=1.25,zorder=2)
                axis.plot([low,high],[index,index],linestyle='none',marker='|',markersize=4,
                          color='#235f82',zorder=2)
            axis.scatter([mean],[index],s=22,color='#235f82',edgecolors='white',linewidths=.35,zorder=3)
            if low is None:
                axis.annotate('no CI',(mean,index),xytext=(4,5),textcoords='offset points',fontsize=8)
        lower,upper = min(values),max(values)
        span = upper-lower
        axis.set_xlim((lower-.13*span,upper+.13*span) if span else (-1,1))
        axis.axvline(0,color='#777777',linewidth=.8,zorder=1)
        axis.set_ylim(4.55,-.55)
        axis.set_yticks(range(5),[label for _,_,_,label in CONTRASTS])
        axis.tick_params(axis='y',length=0,pad=6)
        axis.xaxis.set_major_locator(MaxNLocator(nbins=3))
        axis.xaxis.set_major_formatter(FuncFormatter(lambda value,_:f'{value:.3g}%'))
        axis.grid(axis='x',alpha=.13,linewidth=.5)
        ns = sorted({row['n_pairs'] for row in rows if row['n_pairs'] is not None})
        n_label = f'n={ns[0]} paired blocks' if len(ns)==1 else (
            'n varies; see data CSV' if ns else 'n unavailable')
        axis.set_title(f'{REGIME_LABELS[regime]}\n{n_label}',fontsize=8.5,pad=9)
    figure.text(.59,.135,'Mean paired area change (%) · independent panel scales',
                ha='center',fontsize=8)
    figure.text(.5,.078,'Negative favors the first named condition in each row.',ha='center',fontsize=8)
    footnote = 'VM · unadjusted 95% whole-block bootstrap intervals'
    if source.get('synthetic'):
        footnote = 'SYNTHETIC TEST ONLY · '+footnote
    elif source.get('complete') is not True:
        footnote = 'INCOMPLETE ANALYSIS · '+footnote
    figure.text(.5,.025,footnote,ha='center',fontsize=8)
    return figure,matplotlib.__version__


def export(analysis_path, output):
    analysis_path,output = Path(analysis_path),Path(output)
    data = analysis_path.read_bytes()
    source = json.loads(data)
    if source.get('schema') != 'bpos-campaign-analysis-v1' or source.get('role') != 'evaluation':
        raise ValueError('a bpos-campaign-analysis-v1 evaluation result is required')
    if source.get('bootstrap',{}).get('confidence') != .95:
        raise ValueError('source must identify 95% bootstrap intervals')
    points,secondary = plot_points(source),secondary_rows(source)
    # Refuse overwriting before constructing or writing any output artifact.
    output.mkdir(parents=True,exist_ok=False)
    figure,matplotlib_version = draw(points,source)
    pdf_metadata = {'Title':'BackpressureOS paired percentage effects',
                    'Author':'Hitansh Paliwal',
                    'Subject':'VM results; unadjusted 95% whole-block intervals; mean paired percentage changes'}
    figure.savefig(output/'paired-percentage-effects.pdf',metadata=pdf_metadata)
    figure.savefig(output/'paired-percentage-effects.png',dpi=160,
                   metadata={'Description':pdf_metadata['Subject']})
    import matplotlib.pyplot as plt
    plt.close(figure)
    write_csv(output/'paired-percentage-effects.csv',points,POINT_FIELDS)
    write_csv(output/'secondary-run-summaries.csv',secondary)
    hashes = {'analysis_path':str(analysis_path.resolve()),'analysis_sha256':sha256(data),
              'report_figures_source_sha256':sha256(Path(__file__).read_bytes()),
              'source_plan_sha256':source.get('plan_sha256'),
              'source_analysis_code_sha256':source.get('analysis_source_sha256',{})}
    with (output/'input-hashes.json').open('x') as stream:
        json.dump(hashes,stream,indent=2,allow_nan=False);stream.write('\n')
    caption = ('Paired mean changes in 1.5 s transition unfinished-request area on the ARM64 VM. '
               'Each panel has its own percentage scale. Points are the source analysis mean of '
               'within-block 100×(treatment−control)/control; they are not ratios of pooled means. '
               'Negative favors the first named condition. Intervals are unadjusted 95% paired '
               'whole-block bootstrap intervals; the five contrasts across three regimes are '
               'descriptive, without familywise multiplicity control. n counts paired whole runs, '
               'not requests or transitions. Missing/blocked estimates are shown as unavailable.')
    if source.get('synthetic'):
        caption = 'SYNTHETIC RENDERING TEST; NOT MEASURED RESULTS. '+caption
    elif source.get('complete') is not True:
        caption = 'INCOMPLETE SOURCE ANALYSIS. '+caption
    metadata = {'schema':'bpos-report-figures-v1','source_complete':source.get('complete',False),
                'synthetic':bool(source.get('synthetic',False)),'figure_size_inches':[7,3.2],
                'minimum_font_size_pt':8,'panel_scales':'independent, percentage units',
                'caption':caption,'input_hashes':hashes,
                'secondary_interpretation':'Source group means and sample SDs of per-run summaries. '
                    'Mean of run p95/p99 is not a pooled-request percentile; no requests are pooled.',
                'statistical_recomputation':'None: means, intervals, counts, and SDs copied from source fields.',
                'render_environment':{'python':sys.version,'platform':platform.platform(),
                                      'matplotlib':matplotlib_version},
                'artifact_sha256':{path.name:sha256(path.read_bytes()) for path in sorted(output.iterdir())}}
    with (output/'figure-metadata.json').open('x') as stream:
        json.dump(metadata,stream,indent=2,allow_nan=False);stream.write('\n')
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--analysis',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True,help='New directory; existing output is never replaced')
    args = parser.parse_args()
    metadata = export(args.analysis,args.output)
    print(json.dumps({'output':str(args.output),'source_complete':metadata['source_complete'],
                      'synthetic':metadata['synthetic'],'analysis_sha256':metadata['input_hashes']['analysis_sha256']}))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
