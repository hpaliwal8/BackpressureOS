BackpressureOS final-report SOURCE DRAFT
Author: Hitansh Paliwal, CSE 506 Operating Systems
Prepared: November 30, 2026

STATUS: NOT READY FOR SUBMISSION.
The current source describes verified M0 baseline, current-backend M1/M2,
M3 correctness-004/pilot-002, and M4 integration-002 results. M4 calibration-003
is underway after calibration-002 exposed a real terminal-accounting race;
calibrated constants and held-out M5 effects remain pending. Failed calibration
and deliberately aborted fault workloads are preserved engineering evidence,
not performance results. No adaptive pipeline benefit is claimed.

The allocation table now uses results/current-backend-001/steps/settled-shares.csv.
Its worst absolute error is 0.31095054113010057 percentage points (0.311 pp),
and per-trial maxima are 0.1794724563, 0.3109505411 and 0.2505524668 pp.
Current publication validation checked 25,290 alternating publications
(25,541 total), 6,101 kernel events, and first expiry at 250.40569 ms.
Earlier M0-M2 archives remain historical evidence for their recorded builds.

This source update was not compiled or rendered. The earlier build-draft-005
PDF had four pages; that count does not verify this edited source. The final
document must be rebuilt, kept at <=5 pages INCLUDING references, and visually
reviewed. scripts/build_report.py provides the pinned Tectonic/cache-aware
build and page-render receipts in a NEW output directory. Template style bytes
and the existing main.tex XeTeX workarounds are unchanged.

No Zoom recording, accessible Zoom URL, repository access grant, instructor
access check, or user approval has been created or asserted. The first-page
recording placeholder and submission warning must remain until those gates pass.
The toolchain/evidence notes below describe the initial source-draft state;
their old M2 table figures are historical, not the updated report's figures.

Files
  main.tex             Two-column, 10-point, US Letter report draft.
  references.bib       Background and local evidence references.
  usenix2019_v3.sty    Exact bytes extracted from the submitted progress bundle.

Template provenance
  Original ZIP (preserved unchanged):
    output/pdf/BackpressureOS_Progress_Report_Nov13_2026_LaTeX_Source.zip
  Member:
    BackpressureOS_Progress_Report_Source/usenix2019_v3.sty
  SHA-256:
    4ed9aa9d0c5daec54ce3b4188a4bf6d3bef3462c79ff65551d567511d3c45ff6
  The draft reuses the course-directed USENIX style from that bundle without
  changing fonts, margins, or column spacing. Confirm the assignment's OSDI '27
  formatting requirements during final review; do not force five pages by
  shrinking the required type or margins.

Build once a LaTeX toolchain is available (no installation performed here)
  cd output/final-report/source
  pdflatex -interaction=nonstopmode -halt-on-error main.tex
  bibtex main
  pdflatex -interaction=nonstopmode -halt-on-error main.tex
  pdflatex -interaction=nonstopmode -halt-on-error main.tex
  pdfinfo main.pdf
  Review every rendered page, all labels, equations, links, table widths,
  references, missing citations, and overfull boxes. The entire final document
  must be at most five pages including references. Page count is not yet known.

Evidence behind the verified claims
  M0: results/m0/20261130T082307Z/verification.json
      results/m0/20261130T082307Z/callback/verification.json
  M1: results/m1/run-final/verification.json
      results/m1/run-final/trial-01/analysis.json
      docs/WEIGHT_PUBLICATION.md
  M2: results/weight-step/run-final/protocol.json
      results/weight-step/run-final/verification.json
      results/weight-step/run-final/settled-shares.csv
      results/weight-step/run-final/reanalysis.json
      results/weight-step/run-final/trial-*/cpu_samples.csv
      results/weight-step/run-final/trial-*/kernel.csv
  The M2 table uses the final series, not the earlier run-001 series. The worst
  absolute settled-share error is 0.5177274482650707 percentage points, rounded
  to 0.518 pp. Each table row's maximum covers every stage in all four settled
  phases of that trial. The favored-stage target is 50%; others target 25%.
  M0-M2 archives describe the sources tested then. Later source changes must
  not be attributed retroactively to those historical builds.

Work needed before removing DRAFT / PENDING text
  1. Resolve M3 correctness and observation-health gates with raw receipts.
  2. Resolve M4 same-manifest integration, calibration freeze, nice restoration,
     and requested/published/consumed/service linkage.
  3. Insert M5 held-out paired effects and uncertainty, per-regime sample counts,
     failures, and overhead. Preserve negative and inconclusive outcomes.
  4. Replace pending evaluation prose with verified results, retaining any
     limitations or unmet commitments explicitly. Do not claim measured benefit
     from M2 allocation response or a single integration smoke run.
  5. Render and inspect <=5 pages; add final evidence/source revision identifiers.
  6. Follow docs/DEMO_RUNBOOK.md for an actual <=5-minute Zoom recording. Put the
     accessible recording URL in the first-page placeholder after it exists.
  7. Verify instructor access to recording and private implementation/evidence.
     The repository URL alone grants no access. Obtain the user's technical,
     demo, sharing, and submission review; do not upload or submit automatically.

Source assistance and inherited code are disclosed in the report. The student
must understand and independently verify the submitted work. No screenshot or
performance result has been fabricated for this draft.
