# Reboot integrity audit

This audit reads `results/m5-evaluation-002` and writes only this new directory.
It executes the unchanged integration validator for correctness/lifecycle gates;
it launches no workloads and computes no cross-condition effects. The current
VM boot began at 2026-11-30 17:29:43 UTC. No campaign or BPOS process was present
when inspected at 17:32:25 UTC.

## Findings

- The saved status lists 190 passed runs, in the original planned order. There
  are 191 attempted run directories and 630 planned runs.
- Runs 1–188 retain matching saved receipt, integration-input, manifest,
  source-helper and binary hashes and pass the current frozen integration
  validator. The declared first-111-run analysis amendment proofs also match.
- Run 189, `b09-quiet-equal`, has empty `analysis.json` and `integration.json`.
  Its surviving raw evidence passes current validation, but its saved
  integration hash cannot be checked against an intact original file.
- Run 190, `b10-contended-frozen`, has substantial evidence loss: its copied
  manifest, weights, logs, environment/source records and analysis files are
  empty. Some request and observation traces survive; these cannot restore the
  missing control and provenance evidence. The saved status is insufficient to
  establish present integrity.
- Run 191, `b10-contended-nice`, is an incomplete, unrecorded attempt with no
  saved completion rows. No conclusion about whether any unrecorded work ran
  can be drawn from that absence.
- `execution.jsonl` has 598 trailing NUL bytes. Its original bytes are retained.
- All 90 unique planned manifests, seven frozen helpers and four compiled
  artifacts match the frozen plan. Every Python script parses and has no NUL
  bytes. All 71 files in run 188's saved source archive are byte-identical to
  the current checkout; the archive decompresses successfully.

## Recovery recommendation

Preserve evaluation002 and its original status, logs and damaged files as an
interrupted campaign with integrity failure. Do not overwrite, fill gaps,
impute controls, select completed blocks, or silently replace runs 190/191.
Do not treat the 188 intact runs as a complete held-out study.

A defensible next experiment is a **separately identified full restart** of all
630 workloads, declared before examining treatment effects. Keep the original
matrix, manifests, randomized order, 30 paired blocks, calibrated constants,
primary metric, binaries and sample size unchanged. Include no selective raw
run carryover. Record the reboot, this audit, both prior campaign identities and
the fixed validator revision in the new provenance; remove the old first-111
reuse declaration from a wholly fresh campaign. Verify the development/runtime
baseline after reboot before execution. Preserve all prior campaigns and
disclose the full restart in the final report. This is a transparent study
restart after external interruption, not a successful continuation of the
original incomplete campaign.

The present audit does not authorize or perform that restart. It reports the
evidence and recommendation to the supervising agent.

## Evidence

- `audit-summary.json`: overall integrity and validator findings.
- `run-audit.json`: each attempted run's gates, failures and exceptions.
- `run-file-inventory.json`: sizes and SHA-256 hashes for every saved run file.
- `campaign-files.json`: original top-level receipts/log hashes and NUL offsets.
- `checkout-integrity.json`: frozen artifact checks and Python syntax inventory.
- `planned-manifests.json`: every unique planned workload hash.
- `archive-source-comparison.json`: independent saved-source byte comparison.
- `audit.py`, `audit.stdout.log`, `audit.stderr.log`: audit source and raw output.
- `SHA256SUMS`: final audit artifact hashes after all output streams closed.

The archived-source comparison corroborates a separate saved copy; the frozen
helper and binary checks additionally have pre-execution plan hashes. No local
hash inventory is an external notarization.
