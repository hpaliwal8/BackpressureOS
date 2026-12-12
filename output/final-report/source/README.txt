BackpressureOS course report

The report uses the USENIX style distributed with the project. The study
directory is results/vm-final-eval-20261211-tGsDKmev/. Its REPRODUCE.md
gives the commands for building the scheduler, running a finite workload
and rebuilding the quantitative analysis from raw measurements.

The two numeric tables come from prepare_report_tables.py in the study
directory. It requires verification.json and complete matched comparisons.
The latency figure comes from evaluation/latency-distributions/latency-cdfs.pdf.
The empirical curves weight whole runs equally. The per-block confidence
intervals in the treatment table are for the absolute primary score.

From the repository root, build a fresh PDF and page previews with

  python3 scripts/build_report.py --output output/final-report/build-NEW

Use a fresh build directory. The script uses the supplied USENIX style,
the pinned Tectonic release and a five-page US Letter check. The recording
link can be added to the first page once the student has recorded the live
demonstration and checked instructor access.
