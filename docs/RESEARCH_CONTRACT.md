# BackpressureOS — study contract

The December VM replication tested all five comparisons again. At 105 requests/s, the full policy had a higher unfinished-request score than cost alone. The other 14 primary intervals included zero. [Updated-controller results](../results/vm-reevaluation-20261210-RpyVrITt/summary.md)

Based on the reviewed Fall 2026 CSE 506 proposal and design. The completed study does not establish an adaptive-policy benefit; its intervals do not prove equivalence or absence of an effect.

November 30 continuation: M0–M4 are verified on the recorded VM, including
calibration-003's selected static `600,900,1500` and frozen `1,1,1.25` controls.
After a VM reboot and evidence integrity loss, evaluation-001/002 are retained
as interrupted engineering evidence. Fresh evaluation-003 preserves the same
630-run design, order, sample count, constants, and runtime artifacts; it
launched at 17:42:10 UTC after a documented between-run durability change in
the campaign driver. Six other helpers remain unchanged, and no old
observations are reused. No held-out effects were inspected in choosing the
whole-study restart. M5 execution and analysis are complete: all 630 fresh runs
are usable and all 15 paired comparisons are available. Every primary and
paired-percentage unadjusted 95% interval includes zero. The [five-page report](../output/final-report/build-final-002/main.pdf)
passed compilation, page checks and agent visual/content review. M6's actual
Zoom recording, instructor access, user review and submission remain open;
the planned local package has not yet been verified. The hypotheses below
are unchanged; see the [evaluation protocol](EVALUATION_PROTOCOL.md),
[current status](NEXT_STEPS.md), and [dated evidence](VALIDATION.md).

## The three required hypotheses

- **H1 cost adaptation:** measured per-stage CPU-cost adaptation vs calibrated static stage weights.
- **H2 live queue feedback:** cost-plus-queue feedback vs cost-only and cost-plus-**frozen downstream multiplier**. The latter separates live telemetry value from a simple downstream bias.
- **H3 custom scheduling:** same Rust controller via `sched_ext` vs ordinary per-thread Linux `nice`. Matching numerical weights does **not** isolate a BPF-map syscall advantage; the schedulers have different internals.

**H4 optional:** if profiling justifies it, move the 20-ms controller from Rust userspace to BPF and compare controller placement. This is not an MVP requirement.

## Fixed workload & measurements

One-to-one, lossless FIFO A->B->C with bounded blocking queues. One worker thread per stage. Offer finite precomputed requests according to an open-loop schedule independent of throughput. Phase vectors [2,3,4], [4,2,3], [3,4,2] have equal nominal total work; each request retains the vector assigned at intended arrival. Stage-local arrival of a new request generation differs from the time the load generator changes its arrivals.

Primary metric: area under **all unfinished offered requests** after a transition, including jobs waiting outside bounded ingress. The run-level primary is the mean clipped area over fixed 1.5-second arrival-transition windows. For a finite drained trace, full-run area separately equals the sum of offered-to-completed response times. `scripts/analyze_pipeline.py` checks complete manifest coverage and this identity; incomplete or invalid traces do not receive normal completed-only performance summaries. `scripts/analyze_campaign.py` analyzes paired whole runs under the [frozen protocol](EVALUATION_PROTOCOL.md). The older `scripts/analyze.py` belongs to the historical callback workflow.

Other metrics: completed throughput, p95/p99, actual worker CPU service, runnable contention, wakeup/dispatch behavior, controller CPU use, BPF-map syscall latency, scheduling overhead. Failure/inconclusive outcomes are valid and should not be hidden.

## Must-haves before final experiments

1. Use identical trace seeds, configured work, baseline queue capacity, affinity, and CPU budget.
2. Verify the BPF scheduler actually selects workers and responds to weight steps; do **not** equate a successful attach with correct service allocation.
3. Verify calibrated static weights and a `nice`-based H3 control. Both passed [M4 integration](../results/m4-integration-002/summary.json); [calibration-003](../results/m4-calibration-003/selected-constants.json) selected the fixed comparison constants. Their [held-out comparisons](../results/m5-evaluation-003/analysis/analysis.json) are now complete, with inconclusive evidence of benefit under this design.
4. Record telemetry sample age, controller lag, effective service response, and genuine runnable contention.
5. Use repeated paired runs, randomized order, held-out workloads, and honest uncertainty: supported / against meaningful benefit / inconclusive.
6. Keep native-Linux and VirtualBox measurements separate. VM scheduling is an external interference source.

## TA feedback

Userspace-to-kernel BPF updates at 50 Hz may have overhead. Do not assume it is expensive, or free. Profile controller CPU time, weight-map update latency, and end-to-end impact. A kernel-resident controller is optional and only warranted by evidence.
