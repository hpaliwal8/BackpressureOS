BackpressureOS final-report REVIEW DRAFT
Hitansh Paliwal, CSE 506 Operating Systems; November 30, 2026

STATUS: TECHNICAL RESULTS COMPLETE; SUBMISSION GATES OPEN.
This source now includes the complete fresh evaluation-003 results, all fifteen
paired effects through the full-width forest figure, primary absolute full-minus-
cost contrasts, selected per-run secondary summaries, overhead, and limitations.
Build and visual status are tied to immutable source/PDF snapshots:
  Current delivery candidate: output/final-report/build-final-002/main.pdf
  Build/page receipt: output/final-report/build-final-002/verification.json
  Visual receipt: output/final-report/build-final-002/visual-review.json
Consult those exact receipts and their source hashes for status; a missing receipt
does not establish success. Prior build-final-001 passed five US Letter pages and
has its own verification.json/visual-review.json, applying only to that snapshot.
Agent build/visual review does not replace the student's technical review.

Primary evidence and identity
  results/m5-evaluation-003/analysis/analysis.json
  Complete: true; planned/usable: 630/630; failures: none.
  Thirty whole-run paired blocks per contrast/regime; no final exclusions.
  Analysis SHA256 db302713a50d291d7771233b75d8d43ac11456f3e8065fce713905a42014fe8b
  Plan SHA256 7c903bd4f11d38f539d4752a6dbe3e373d6e3c4a1ccc0b79649c70549695a14e
  Git base b2959cd4d259e34100b11a8f9c073e4a39df93d2; dirty source archived per run.
  All 15 absolute and percentage 95% intervals include zero. This does not prove
  equivalence or absence of benefit elsewhere. Bootstrap: 20,000 whole-block
  resamples; intervals unadjusted/exploratory across 15 contrasts.
  Primary full-minus-cost absolute differences (request*ms):
    quiet -48.621 [-124.374, 0.920]
    contended -84.665 [-441.853, 215.366]
    queue-building -12102.775 [-27956.243, 1505.611]
  Corresponding mean paired percentages:
    quiet -3.768 [-9.220, 0.261]
    contended +4.995 [-8.062, 19.491]
    queue-building -2.092 [-5.111, 0.642]
  Absolute differences and average paired ratios are different estimands.
  Heterogeneous control values can reverse their signs; no outlier was removed.

Figures and secondary summaries
  Embedded: source/figures/paired-percentage-effects.pdf
    Copied from results/m5-evaluation-003/report-figures/; all fifteen effects,
    independent percentage panel scales, n=30 whole-run pairs.
  Table: cost/full/nice in all three regimes; average of 30 per-run mean
    latencies, p99 latencies, and drained throughputs. Descriptive, not a pooled
    request percentile or a paired-effect confidence interval.
  Embedded: source/figures/latency-cdfs.pdf
    Copied from results/m5-evaluation-003/latency-distributions/latency-cdfs.pdf.
    All seven modes/630 runs; equally weighted mean of 30 empirical run CDFs
    per condition; full observed support, no request pooling/trimming or new tests.
  Standalone: results/m5-evaluation-003/pipeline-trace/pipeline-trace.pdf
    Predefined b01-queue_building-full illustration, not a winning-run selection.
    22.371 s drain interval; final cohort reaches C 3.708 s after offered change.
  The forest, CDF and trace each preserve source/artifact hashes alongside data.
  Their appearance within the report is checked by the build-specific visual
  receipt above; standalone figure review is a separate artifact check.
  Added diagnostics: queue-building full uses 7.647 ms stage CPU/request;
  healthy observation-to-backend-completion lag10.515 ms versus A/B/C cohort
  lags1.976/2.022/2.046 s. A sleeping/full-downstream proxy11.29%->0.446% and
  B queue-full dwell33.00%->2.626% compare cost->full; runnable delay rises.
  These are sampled associations without a causal blocking/performance claim.
  Grounding: results/m5-evaluation-003/review-telemetry.json and its independent
  review-telemetry-checks.json receipt.

Earlier verification and failed campaigns
  results/post-reboot-backend-002/steps/verification.json and reanalysis.json:
    clean three-trial series, worst allocation error 0.415 percentage points.
    cpu-share.png and standalone data preserve all settled intervals.
  results/post-reboot-backend-001/: earlier allocation failure retained; a
    264.6 ms refresh gap triggered correct expiry. Cause remains unproven.
  results/m3/correctness-004/; results/m3/pilot-002/; results/m4-integration-002/
  results/m4-calibration-003/selected-constants.json: 48/48, static600,900,1500,
    frozen1,1,1.25, selected from finite grids; no global-optimum claim.
  results/m5-variance-pilot-001/repetition-plan.json: prespecified cap30 after
    formula requested2395 contended blocks; no power/precision guarantee.
  Evaluation-001/002 are preserved failed/interrupted studies. The earlier nice
    readback amendment corroborated one worker-exit skip without measuring actual
    priority. Later driver interruption retained trial119, then reboot damaged
    189/190 and interrupted191. None of those observations enters evaluation-003.
    Fresh003 repeats the complete630 design/order/constants/binaries, with only
    between-run durability and stricter resume integrity changes.
  results/m5-overhead-001/analysis/analysis.json: all9 usable; three diagnostics
    on/off pairs descriptive only. BPF-profile runtime excludes outside-BPF work.
  docs/VALIDATION.md; docs/EVALUATION_PROTOCOL.md; docs/REPRODUCE.md contain details.

Remaining delivery gates
  python3 scripts/build_report.py --output output/final-report/build-NEW
  Use a new directory; visually review every page, figure, table, equation and
  citation. At most5 pages INCLUDING references, two columns,10point, US Letter.
  Do not alter fonts, margins, or template to fit. The first-page REVIEW DRAFT
  warning and Zoom placeholder are intentional and must stay until gates pass.
  Record a genuine <=5-minute Zoom demo showing algorithm/workload/live scheduler;
  check readability, audio, duration and instructor access; insert accessible link.
  Grant/verify private implementation and evidence access, and obtain student
  technical/submission review. None of these external actions is claimed done.
  Source inspection confirms numerical/citation consistency only, not final
  formatting or student review.

Template provenance (style unchanged)
  output/pdf/BackpressureOS_Progress_Report_Nov13_2026_LaTeX_Source.zip
  member BackpressureOS_Progress_Report_Source/usenix2019_v3.sty
  SHA256 4ed9aa9d0c5daec54ce3b4188a4bf6d3bef3462c79ff65551d567511d3c45ff6
  Existing XeTeX compatibility settings remain; required type/margins unchanged.
  Borrowed scx_simple foundation and ChatGPT/Codex assistance are acknowledged.
