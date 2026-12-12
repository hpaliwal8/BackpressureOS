BackpressureOS course report

The report uses the USENIX style distributed with the project. The study
directory is results/vm-final-eval-20261211-tGsDKmev/. Its REPRODUCE.md
gives the commands for building the scheduler, running a finite workload
and rebuilding the quantitative analysis from raw measurements.

The first two tables come from prepare_report_tables.py in the study
directory. It requires verification.json and complete matched comparisons.
The third table splits latency at admission to the first queue. The study
subdirectory report-audit-rVqkFmqS contains check_metrics.py and its output,
metrics.json. Run it with Python 3.14 for the independent calculations.
The figure uses evaluation/latency-distributions/latency-cdf-grid.csv with
one common logarithmic axis. Run draw_latency.py from that audit directory
with Matplotlib and --output pointing to a new PDF to reproduce it.
Each of the 30 runs per condition contributes equally to its curve.

From the repository root, build a fresh PDF and page previews with

  python3 scripts/build_report.py --output output/final-report/build-NEW

Use a fresh build directory. The script uses the supplied USENIX style,
the pinned Tectonic release and a five-page US Letter check. The recording
link can be added to the first page once the student has recorded the live
demonstration and checked instructor access.
