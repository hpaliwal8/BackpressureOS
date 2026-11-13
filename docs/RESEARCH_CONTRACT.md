# BackpressureOS — study contract

Based on the reviewed Fall 2026 CSE 506 proposal and design; no performance claims are established yet.

## The three required hypotheses

- **H1 cost adaptation:** measured per-stage CPU-cost adaptation vs calibrated static stage weights.
- **H2 live queue feedback:** cost-plus-queue feedback vs cost-only and cost-plus-**frozen downstream multiplier**. The latter separates live telemetry value from a simple downstream bias.
- **H3 custom scheduling:** same Rust controller via `sched_ext` vs ordinary per-thread Linux `nice`. Matching numerical weights does **not** isolate a BPF-map syscall advantage; the schedulers have different internals.

**H4 optional:** if profiling justifies it, move the 20-ms controller from Rust userspace to BPF and compare controller placement. This is not an MVP requirement.

## Fixed workload & measurements

One-to-one, lossless FIFO A->B->C with bounded blocking queues. One worker thread per stage. Offer finite precomputed requests according to an open-loop schedule independent of throughput. Phase vectors [2,3,4], [4,2,3], [3,4,2] have equal nominal total work; each request retains the vector assigned at intended arrival. Stage-local arrival of a new request generation differs from the time the load generator changes its arrivals.

Primary metric: area under **all unfinished offered requests** after a transition, including jobs waiting outside bounded ingress. For a finite drained trace, full-run area equals sum of offered-to-completed response times. `scripts/analyze.py` checks this identity and reports per-arrival-transition area.

Other metrics: completed throughput, p95/p99, actual worker CPU service, runnable contention, wakeup/dispatch behavior, controller CPU use, BPF-map syscall latency, scheduling overhead. Failure/inconclusive outcomes are valid and should not be hidden.

## Must-haves before final experiments

1. Use identical trace seeds, configured work, baseline queue capacity, affinity, and CPU budget.
2. Verify the BPF scheduler actually selects workers and responds to weight steps; do **not** equate a successful attach with correct service allocation.
3. Implement calibrated static weights and a `nice`-based H3 control; these are **not implemented in this scaffold**.
4. Record telemetry sample age, controller lag, effective service response, and genuine runnable contention.
5. Use repeated paired runs, randomized order, held-out workloads, and honest uncertainty: supported / against meaningful benefit / inconclusive.
6. Keep native-Linux and VirtualBox measurements separate. VM scheduling is an external interference source.

## TA feedback

Userspace-to-kernel BPF updates at 50 Hz may have overhead. Do not assume it is expensive, or free. Profile controller CPU time, weight-map update latency, and end-to-end impact. A kernel-resident controller is optional and only warranted by evidence.
