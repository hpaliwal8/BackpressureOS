# BP-OS scheduling and evaluation audit, December 11, 2026

The scheduler can consume and charge the exact published weights while delivering nearly equal CPU shares to two runnable workers. The completion scores in the two archived studies agreed with the benchmark's final request table and sampled stage-C completion times.

## Weight changes lose their effect with two runnable workers

Five diagnostic trials used the existing release binaries, one worker CPU, and the normal static-mode pipeline runner. An initial request qualified the policy. A subsequent burst produced overlapping compute intervals. In the two-worker case A was processing request 2, B was processing request 1, and C was idle. The three-worker case measured A processing request 3, B processing request 2, and C processing request 1. Each measurement trimmed 50 ms at both ends of the overlap. Every in-window worker sample showed the expected active workers runnable and computing. Kernel CPU deltas and separately sampled worker CPU counters agreed. All five trials drained, passed the existing integration gate, and cleaned up. [Two-worker protocol](probe.py) · [Three-worker protocol](three_probe.py) · [Analysis](pair_shares.py)

| Active workers | Requested share of the active workers | Observed share of the active workers |
|---|---|---|
| A, B | 80%, 20% | 50.06%, 49.94% |
| A, B | 20%, 80% | 50.03%, 49.97% |
| A, B | 50%, 50% | 50.10%, 49.90% |
| A, B, C | 70%, 15%, 15% | 50.75%, 24.67%, 24.58% |
| A, B, C | 15%, 70%, 15% | 24.86%, 50.08%, 25.06% |

In the two-worker trials, every complete kernel run in the 1.96–2.04 s windows consumed the configured weight. In the three-worker trial favoring A, one temporary equal-weight fallback accounted for 1.17% of in-window CPU and is included. The other three-worker trial consumed the configured vector throughout the window. These figures describe the five tested windows. [Two-worker results](pair-shares.json) · [Three-worker results](three-shares.json)

BP-OS gives every queued worker the same 1 ms slice. When Linux calls the dispatcher, the outgoing worker has yet to rejoin the shared queue. The dispatcher unconditionally moves a waiting task to the local queue. With two active workers, there is just one waiting candidate regardless of their relative virtual times. The two-worker A-favored trace changed stages 1,019 times across 1,023 successive dispatch pairs. The existing three-worker step test tops out at a 50% target. Include the runnable outgoing worker in the scheduling decision, or implement service-proportional slices with a consistent accounting rule. Keep both reversed-weight probes as regression gates. [Dispatcher](../../bpf/scx_bpos.bpf.c#L127) · [Kernel scheduling order](kernel-source-excerpts.txt) · [Existing allocation probe](../../crates/bpos-benchmark/src/bin/weight-probe.rs)

In December's full-policy runs at 105 requests/s, 2,451 of 11,214 healthy controller ticks in the scored windows referenced snapshots with exactly two runnable workers. On 2,149 of those ticks one worker was assigned at least 55% of the pair's combined weight. These sampled states establish exposure to the condition. The historical campaign lacks per-dispatch traces for these runs, so the effect on its primary score cannot be recovered from this check. [Archived exposure](exposure.json)

## The kernel can refill a nominal 1 ms slice while the same worker continues

Without an explicit decision to renew a bounded slice, the matching kernel can keep the last runnable worker and refill from its default slice. In the corrected ARM64 105 requests/s trace, 3,896 of 7,189 healthy custom-enqueue runs began with 1 ms yet stopped with more than 1 ms remaining. In five of these, an observation taken entirely inside the same run also saw a different worker runnable on the same CPU. In the clearest case at least 3.96 ms elapsed after that observation before the running worker stopped. This distinguishes an in-run refill from entering a run through a bypass path. Refilling while alone can save work. If the policy relies on 1 ms reconsideration under renewed contention, it needs to handle slice renewal or competitor arrival explicitly. [Kernel source](kernel-source-excerpts.txt) · [Witnesses and input hashes](refills.json)

## The integration gate accepts contradictory completion timestamps

On a temporary copy of the corrected full run, changing only the completion journal reduced the primary score from 2,596.58 to 86.19 request-ms. The new times preserved all IDs, FIFO order, admission bounds and phase-leader times. The integration gate still reported full verification. The final request table contradicted 1,884 of the fabricated times. Sampled stage-C counters independently exposed 881 discrepancies. Cross-check and hash the final request table, and compare each stage-C count and last-sample timestamp to the completion of FIFO request count minus one. This is a pre-checkpoint validation defect. [Probe and archive checks](crosscheck.py) · [Results](crosscheck.json)

The genuine December and observer-follow-up archives passed these cross-checks for all 1,379,700 request records, 683,041 distinct per-run sampled completions, and all terminal stage counts. The two files written by the benchmark share the same completion clock. Their agreement demonstrates consistency of the recorded outputs. [Per-run checks](run-crosschecks.csv)

These trials diagnose service allocation on the VM. A comparison on a corrected scheduler is needed to measure any effect on request performance.
