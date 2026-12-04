# Milestone status — November 30, 2026

The milestone numbering and completion gates are in
[AGENT_HANDOFF.md](AGENT_HANDOFF.md#9-milestones-derived-from-the-submitted-report).
This status preserves the research contract and H1–H3. Current-binary evidence
supersedes earlier snapshots only for the checks explicitly rerun.

| Milestone | Status | Evidence or remaining gate |
|---|---|---|
| M0 — development baseline | Verified | Recorded builds/tests, baseline and custom callback execution, clean detach; historical artifacts retained |
| M1 — coherent publication | Reverified after reboot | [Post-reboot publication suite](../results/post-reboot-backend-001/publication/verification.json): coherent consumed tuples and fault/expiry checks passed |
| M2 — CPU allocation | Clean post-reboot repeat passed | [Three repeated trials](../results/post-reboot-backend-002/steps/verification.json): maximum settled error 0.415108 percentage points; original post-reboot freshness failure preserved |
| M3 — comparable workload and observations | Verified on current benchmark | [Correctness-004](../results/m3/correctness-004/verification.json), all nine cases; [pilot-002](../results/m3/pilot-002/verification.json), all three regimes; terminal counter race fixed and rerun |
| M4 — integrated comparisons | Integrated and calibrated | [Integration-002](../results/m4-integration-002/summary.json): all seven modes and two watchdog tests; [calibration-003](../results/m4-calibration-003/selected-constants.json): 48/48 runs, selected static `600,900,1500`, frozen `1,1,1.25` |
| M5 — controlled evaluation | Execution and analysis complete | [630/630 campaign](../results/m5-evaluation-003/campaign-status.json), [all 15 comparisons](../results/m5-evaluation-003/analysis/analysis.json), and [driver receipt](../results/study-004/verification.json) passed. All primary/paired-percentage intervals include zero; benefit is not established. |
| M6 — final deliverables | Report and terminal rehearsal verified; external gates open | [Report build](../output/final-report/build-final-002/verification.json) and [independent review](../results/study-004/report-independent-review.json): five US Letter pages/all-page review passed. [Rehearsal](../results/demo/rehearsal-001/verification.json): 1,500 requests/full integration/cleanup, 17.76 s. Real ≤5-minute Zoom recording, user review, access and submission remain. |

M5's complete evidence does not establish a held-out pipeline performance
benefit; it also does not prove equivalence or absence of an effect. The calibrated
settings are selected from finite candidate sets; they are neither global
optima nor proof of improvement. Frozen applies a constant 25% stage-C
cost-score bias while costs continue to adapt. Static holds the configured
vector on qualified healthy ticks and uses equal startup/fault fallback.

[VALIDATION.md](VALIDATION.md#november-30-current-m4-integration-and-completed-calibration)
records current facts, retained failures, source provenance and limitations.
[CONTROLLER_INTEGRATION.md](CONTROLLER_INTEGRATION.md) explains backend behavior,
watchdog versus kernel-expiry semantics, diagnostics, and exact reproduction
commands. [TELEMETRY.md](TELEMETRY.md) documents the observation protocol.

The latest [recovery record](VALIDATION.md#november-30-vm-reboot-and-whole-study-restart)
supersedes the running-evaluation status in the history below. The VM booted at
17:29:43 UTC. Evaluation-002's 190 accepted status records do not establish
190 intact runs: the audit found 188 intact, run 189 with lost derived files
but valid raw data, and run 190 with zero-byte integration, manifest, weights, analysis,
and source files; run 191 is partial. All surviving files are retained. A
whole-study restart, with no held-out effects inspected, replaces the entire
interrupted sample rather than selecting runs by outcome. The
[evaluation-003 plan](../results/m5-evaluation-003/plan.json) preserves the design,
order, constants, and four runtime artifacts. Six measurement helpers/validator
remain unchanged; the campaign driver gained between-run durability checks
before the final plan freeze. Post-reboot
[Linux smoke](../results/smoke/run-20261130T173257Z-ZiEcui/run/verification.json)
and its [integration analysis](../results/smoke/run-20261130T173257Z-ZiEcui/integration.json)
passed. Evaluation-003 launched at 17:42:10 UTC, recorded detached PID 4562,
under final plan SHA-256
`7c903bd4f11d38f539d4752a6dbe3e373d6e3c4a1ccc0b79649c70549695a14e`.
The original post-reboot allocation series and its freshness failure are
retained; all three clean-repeat trials passed unchanged gates. The real
terminal rehearsal also passed; none of these establishes a performance benefit.

The following paragraphs describe the preserved, superseded study history.

The original [evaluation stop receipt](../results/m5-evaluation-001/campaign-status.json)
records 110 accepted runs and the failed analysis at `b06-queue_building-nice`;
111 workload directories are preserved. That last workload's lifecycle receipt
passed and recorded clean teardown, while the strict integration analyzer
reported `nice_identity_or_readback_missing`. The
[amendment receipt](../results/m5-evaluation-002/amendment-verification.json)
records unchanged raw hashes and completion metrics for all 111 copied runs;
uniform revalidation passed, with one corroborated worker-exit readback skip.
Independent provenance review passed, checking 2,299 raw-file hashes and
seven frozen helpers. Execution resumed at run 112, `b06-queue_building-full`.
No held-out effects have been
inspected, no attempted workload is being excluded, and calibration-003's
selected constants remain fixed. See the
[dated amendment record](VALIDATION.md#november-30-m5-pause-and-analysis-only-amendment).

The later [supervisor interruption](../results/study-002/supervisor-interruption.json)
returned tool-session status 143 during run 119; its signal source is unlogged.
That finite workload passed and cleaned up, and the missing integration receipt
passed under the same frozen validator. No rerun or plan change was needed.
The [detached finite supervisor](../results/study-003/launch.json) resumed at
run 120 under evaluation-002. Both interruptions fall within block 6 and must
remain in the final limitations, with all runs and all 30 blocks retained.

## Completed M5 gates

The required execution/analysis gates are now complete. All 630 fresh runs
passed, and all five contrasts in each of three regimes have 30 paired blocks.
The [analysis](../results/m5-evaluation-003/analysis/analysis.json) reports no
issues or failures; every primary and relative interval includes zero. The
20,000-resample intervals are unadjusted, descriptive, and limited to this VM.
The selected constants and interrupted-study records remain unchanged.

Available artifacts include the [paired-effect table](../results/m5-evaluation-003/analysis/paired-effects.csv),
[report figure](../results/m5-evaluation-003/report-figures/paired-percentage-effects.pdf),
[latency CDFs](../results/m5-evaluation-003/latency-distributions/latency-cdfs.pdf),
[diagnostics](../results/m5-evaluation-003/diagnostics/diagnostics.json),
[predefined trace](../results/m5-evaluation-003/pipeline-trace/pipeline-trace.pdf),
and [overhead analysis](../results/m5-overhead-001/analysis/analysis.json).
Diagnostics cover all 630 runs; CDFs average run-level empirical distributions
and have no confidence bands. The trace is an illustration, not a paired
effect. Acquisition time is not total observer CPU cost; BPF runtime is not
total scheduler overhead. Preserve these limits in final report review.

## M6 gates

The [final report](../output/final-report/build-final-002/main.pdf) passed the
five-page US Letter build gate, all-page agent visual review, and independent
content review. User technical review remains pending. Preserve this report
and the verified terminal rehearsal in the planned `output/final-delivery-001`
package; packaging is not yet verified at this documentation freeze, and its
generated `DELIVERY_STATUS.json` is authoritative. An actual accessible Zoom
recording, instructor access and submission arrangements remain separate gates. GitHub publication,
sharing and submission require explicit user authorization. Optional H4 stays
deferred unless measured userspace overhead justifies it after required work
is secure.

The [read-only GitHub access check](../results/m6-access-check-001/verification.json)
returned 404 through the connector. It did not establish private-repository or
instructor access and does not prove the repository is absent. No sharing
changes occurred. The real Zoom link, access checks, user review, and submission
remain pending; local packaging does not close these gates.
