# Execution checkpoint — final evaluation complete

November 30, 2026, UTC. M0–M5 have recorded validation evidence. Fresh
evaluation-003 completed all 630 planned runs; the study-004 driver finished
analysis, report figures, diagnostics and the predefined trace at 21:28:25 UTC.
All runs passed lifecycle, cleanup, integration and between-run evidence
checkpoints. No workload or supervisor remains; sched_ext is disabled.

Final plan SHA-256:
`7c903bd4f11d38f539d4752a6dbe3e373d6e3c4a1ccc0b79649c70549695a14e`.
The four binaries and seven frozen helpers retain their recorded identities.
Do not overwrite existing experiments or treat current Git HEAD alone as their
source identity; source snapshots include local changes.

## Final findings

- `results/m5-evaluation-003/analysis/analysis.json`: 630 usable runs, zero
  failures/issues, 30 paired blocks per regime and contrast. All 15 absolute
  and all 15 mean-paired-percentage 95% intervals include zero. Neither
  adaptive benefit nor equivalence is established.
- Queue-building full minus cost-only primary area is −12,102.775 request·ms
  [−27,956.243, +1,505.611]. Mean paired percentage change is −2.092%
  [−5.111%, +0.642%]. These are distinct estimands; percentage effects are not
  ratios of pooled means.
- Independent review reproduces all paired estimates/intervals exactly and
  checks secondary/diagnostic summaries, current input identities and status
  receipts: `results/m5-evaluation-003/review-telemetry-checks.json`.
- Final forest, descriptive latency CDFs and predefined first-block queue/full
  trace are under `report-figures/`, `latency-distributions/`, `pipeline-trace/`
  in evaluation-003. Diagnostic summaries are under `diagnostics/`.
  Agent figure inspection is in `results/study-004/figure-review.json`.
- Final Python suite: 125 tests passed with one plotting-environment skip;
  that rendering test passed separately in the analysis venv. Logs are
  `results/study-004/final-python-tests.log` and `final-cdf-render-test.log`.
  Earlier release, Rust tests, clippy, BPF and loader build receipts remain in
  `results/m3/build-002/` and `results/m3/backend-build-002/`.

## Preserved recovery history

The VM rebooted at 17:29:43 UTC. Evaluation-002 retained 190 accepted status
records, but only the first 188 had intact required evidence; 189 lost derived
receipts, 190 lost raw/control/provenance inputs, and 191 was incomplete.
Evaluation-001/002 and `results/reboot-audit-001/` remain untouched engineering
history. No prior observations enter evaluation-003. The entire 630-run design
was rerun with identical workload specs/order/N/constants/runtime binaries,
before examining held-out effects. The orchestration-only durability change
adds inter-run fsync and atomic status publication; it cannot guarantee the
host/storage honors those operations.

Post-reboot smoke and publication passed. Allocation series 001 failed its
unchanged freshness gate after a 264.598 ms refresh gap and 15 expired reads;
concurrent dependency installation may have contributed, causation unproven.
The complete clean repeat in `results/post-reboot-backend-002/steps/` passed
3/3 trials with worst settled error 0.415108 percentage points. Its raw
reanalysis, 36-row settled-share CSV and CPU-share plot are preserved there.

## M6 and delivery status

The real live terminal rehearsal in `results/demo/rehearsal-001/` passed all
1,500 requests, full kernel integration and cleanup in 17.76 seconds. Its
actual timestamped cast is **not a Zoom recording**.

Report source is `output/final-report/source/`. The five-page US Letter PDF at
`output/final-report/build-final-002/main.pdf` passed build and all-page agent
visual review; adjacent verification/visual-review receipts identify it by
SHA-256 `6474722988d8ea6b58f0f38392448532616b3ce37619ba8b342131428e80a98a`.
The local delivery target is `output/final-delivery-001/`; its
`DELIVERY_STATUS.json` is authoritative for packaging success and hashes.
Never infer a completed package merely from a prepared script or this note.

The remaining M6 gates require an actual ≤5-minute Zoom recording and accessible
URL in the report, verified instructor implementation/recording access, and
the user's technical/content and submission review. The read-only connected
GitHub check returned 404 and did not establish private repository access;
see `results/m6-access-check-001/verification.json`. It does not prove absence.
No Git push, sharing change, publication or submission has been performed.

Analysis environment: `/tmp/bpos-analysis-venv`; pinned dependency list under
`results/post-reboot-backend-001/`. Report builder verifies its Tectonic release
and records its bundle/cache identity. Future reproduction must use new output
paths and preserve both passing and failed evidence.
