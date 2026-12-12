# Dispatch and score verification on the ARM64 VM

BP-OS now gives a continuously runnable worker the requested majority of CPU time in the two- and three-worker probes. The dispatcher compares the current worker's projected virtual time with the earliest queued worker before deciding whether to switch. It uses 1 ms grants on renewal, direct dispatch, and last-worker re-enqueue. All workers shared one guest CPU in these tests. [Scheduler](../../bpf/scx_bpos.bpf.c) · [Previous audit](../scheduling-audit-20261211-M77vnr5v/summary.md)

## Allocation

The permanent competition suite ran four phases in each of three independent scheduler attachments. The table gives the favored worker's range over all three repetitions. Each measurement covered the final four seconds of a five-second phase. The gate checks worker states, kernel events, per-thread CPU clocks, aggregate utilization and the original five-percentage-point tolerance. The largest absolute error across all stages and phases was 0.036 percentage points, rounded up. [Protocol](competition/protocol.json) · [Three trial receipts](competition/verification.json)

| Active workers | Favored worker | Target | Measured CPU share |
|---|---|---:|---:|
| A, B | A | 80% | 79.97–80.03% |
| A, B | B | 80% | 79.98–80.01% |
| A, B, C | A | 70% | 69.98–70.02% |
| A, B, C | B | 70% | 69.98–70.01% |

The original pipeline manifests gave A 80.03%, 20.00% and 50.01% of measured kernel CPU in the two-worker windows. Before the fix those values were 50.06%, 50.03% and 50.10%. The three-worker pipeline trial favoring B gave B 69.80%. In the trial favoring A, the three prespecified requests no longer overlapped, so that pipeline window has no allocation estimate. The independently repeated competition suite supplied a measured three-worker window for that case. [Window measurements and hashes](final-dispatch-and-scores.json)

The original publication stress and fault suite passed, including 23,009 alternating writes. The original three-repetition step and expiry suite also passed. The six revision-3 pipeline trials passed full integration, and all nine dry-controller lifecycle cases passed. The live runs cleaned up and returned sched_ext to disabled. [Publication](publication/verification.json) · [Weight steps](steps/verification.json) · [Lifecycle checks](lifecycle/verification.json)

## Slice and scoring checks

The full-policy diagnostic at 105 requests/s drained all 1,890 requests. Across 11,257 recorded runs, the largest starting slice was 1,000,000 ns and the largest remaining slice was 998,083 ns. The kernel reported zero event drops and zero storage failures. These measurements describe slice endpoints. Consecutive grants and guest scheduling can extend the wall-clock interval between switches. The single trial's mean transition area was 22,355.68 request-ms. A performance comparison requires matched runs across policies on this build. [Raw kernel trace](full-105/kernel.csv) · [Integration receipt](full-105/integration.json)

A drained run earns a score only after its completion journal agrees with the final request table, the sampled stage-C timestamps, and the terminal counts for all stages. Measurement revision 3 hashes those inputs. Two temporary copies of the earlier 105 requests/s trace reproduced the audit fault. Changing only the journal failed the table check. Changing the journal and matching table failed the stage-C check. Both yielded null primary and secondary scores. The authentic trace retained its original 2,596.58 request-ms score. [Corruption checks](final-dispatch-and-scores.json)

The revised scorer reproduced all primary and secondary metrics for 630 December runs and 120 observer-follow-up runs, covering 1,379,700 completions. Those scores describe the scheduler build captured in each archive. [Archive replay](archive-scores.json) · [Replay script](verify.py)

The initial A-favored trial used the earlier scoring receipt format. The first B-favored trial exposed a validator error when the observer emitted repeated complete terminal frames during shutdown. Both initial trials are preserved. The corrected check verifies each terminal frame, and fresh A- and B-favored trials passed the revision-3 gates. [Initial B-favored receipt](favor-b/analysis.json) · [Fresh A trial](favor-a-repeat/integration.json) · [Fresh B trial](favor-b-repeat/integration.json)

The workspace passed 34 Rust tests, 182 Python tests, Rust formatting and Clippy with warnings denied. The BPF object built against the guest kernel tree and attached live. [Rust tests](rust-tests.log) · [Python tests](final-python-tests.log) · [Clippy](clippy-clean.log) · [BPF build](build.log) · [Verified source and object hashes](verified-source.sha256)
