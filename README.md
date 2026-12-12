# BackpressureOS — Rust userspace + C/eBPF scheduler

**Stony Brook University · CSE 506 · Fall 2026**

A research prototype studying adaptive CPU allocation in a lossless, three-stage pipeline with moving processing costs. A Rust benchmark and controller use a C/eBPF `sched_ext` scheduler loaded through Rust `libbpf-rs`.

BP-OS can steer the CPU. When three busy workers competed, B received 50.007% of their CPU time against a 50% target. In the pipeline evaluation, adding live queues to cost alone showed no clear advantage at 40, 105 or 160 requests/s. At 160/s the full policy averaged 12.6 more unfinished requests during the scoring window than a calibrated fixed downstream bias (unadjusted 95% interval 0.3 to 26.0 more). All 630 trials and 1,152,900 requests completed on the ARM64 VirtualBox guest. [Verified results](results/vm-final-eval-20261211-tGsDKmev/summary.md) · [Five-page report](output/final-report/build-final-008/main.pdf) · [Interactive diagrams](https://backpressure-os-scheduler.brave-eel-2028.chatgpt.site)

## Verified evidence and remaining work

| Gate | Evidence | What it establishes |
|---|---|---|
| M0 | [Baseline](results/m0/20261130T082307Z/verification.json), [measurement environment](results/vm-final-eval-20261211-tGsDKmev/steps-confirmation/environment.json) | The measurement guest ran Linux 7.0.0-48-generic. |
| M1 | [Publication checks](results/vm-final-eval-20261211-tGsDKmev/publication/verification.json) | Coherent publication, invalid inputs and expiry passed on the measurement kernel. |
| M2 | [Allocation confirmation](results/vm-final-eval-20261211-tGsDKmev/steps-confirmation/verification.json), [all attempts](results/vm-final-eval-20261211-tGsDKmev/summary.md#when-could-the-policy-help) | All three confirmation trials passed, with a worst settled error of 0.036 percentage points. Seven of nine attempts passed overall. |
| M3 | [Correctness suite](results/m3/correctness-004/verification.json), [workload plan](results/vm-final-eval-20261211-tGsDKmev/evaluation/plan.json) | Replay identity, clipped finite-trace analysis, observation freshness, and restart and fault handling. |
| M4 | [Full diagnostic](results/vm-final-eval-20261211-tGsDKmev/smoke-full/integration.json), [calibration](results/vm-final-eval-20261211-tGsDKmev/calibration/selected-constants.md) | The kernel consumed published weights. All 48 calibration runs passed, selecting static weights 750/1000/1250 and fixed cost multipliers 1/1/1.5. |
| M5 | [Audit](results/vm-final-eval-20261211-tGsDKmev/verification.json), [paired effects](results/vm-final-eval-20261211-tGsDKmev/evaluation/analysis/paired-effects.csv), [independent replay](results/vm-final-eval-20261211-tGsDKmev/reproduction/verification.json) | All 15 planned comparisons use 30 matched pairs. A second analysis reproduced the treatment and diagnostic tables byte for byte. |
| M6 | [Report review](output/final-report/build-final-008/visual-review.json), [recording script](output/presentation-script.md), [live rehearsal](results/vm-final-eval-20261211-tGsDKmev/terminal-rehearsal.json) | The report fits five US Letter pages. The live demo completed 1,500 requests with clean teardown. Page 1 links to the 3 min 32 s Zoom recording. Instructor access to the implementation and student review are pending. |

All three workers shared one guest CPU. At 160 requests/s, 123 of 150 full-policy scoring windows ended before stage A started processing work from the new phase. The host CPU cap and load were unavailable. The plans, raw traces, failed allocation attempts and interrupted campaign are preserved. [Queue and CPU diagnostics](results/vm-final-eval-20261211-tGsDKmev/evaluation/diagnostics/diagnostic-groups.csv) · [Latency distributions](results/vm-final-eval-20261211-tGsDKmev/evaluation/latency-distributions/latency-cdfs.pdf) · [Interruption audit](results/vm-final-eval-20261211-tGsDKmev/interruption-audit.json) · [Engineering history](docs/VALIDATION.md)

## Build and run

Use a Linux guest with sched_ext, BTF and CPUs 0 and 1 available. In a separate checkout, set `LINUX_TREE` to a disposable matching Linux source tree with `tools/sched_ext`. From the repository root, run the following.

```bash
make check-kernel
make build bpf loader
make test
make smoke
```

The reproduction guide includes a single live workload, exact campaign commands and an offline replay of the published results. The implementation archive contains all 28 frozen repository sources. [Reproduction guide](results/vm-final-eval-20261211-tGsDKmev/REPRODUCE.md) · [Implementation snapshot](results/vm-final-eval-20261211-tGsDKmev/steps-confirmation/source.tar.gz) · [Source audit](results/vm-final-eval-20261211-tGsDKmev/source-audit.json)

## Components and current interfaces

| Component | Responsibility |
|---|---|
| `bpos-benchmark` | Replay explicit arrival/operation manifests; bounded queues; measured compute service; observation and stage-transition CSVs. |
| `bpos-policy` | Cost estimation, queue correction, smoothing, and weight quantization. |
| `bpos-controller` | Read coherent observations, enforce freshness, and actuate through dry, BPF, or Linux nice backends. |
| `bpos-ipc` | Shared-memory telemetry ABI 3, thread enrollment, and locked BPF map access. |
| `scx_bpos.bpf.c` | Worker-only weighted virtual-time scheduling, publication fallback, and optional consumed-weight diagnostics. |
| `weight-probe` | Independent allocation checks using real worker thread CPU clocks. |
| `bpos-loader` | Load/attach, pin owned maps, collect diagnostics, and detach. |

The four-crate userspace workspace has no external dependencies. The separate loader uses `libbpf-rs`. The **32-byte BPF weight map ABI 2** and **shared-memory telemetry ABI 3** are different interfaces; rebuild compatible components together. See [weight publication](docs/WEIGHT_PUBLICATION.md), [telemetry consistency](docs/TELEMETRY.md), and [controller integration](docs/CONTROLLER_INTEGRATION.md).

Use `scripts/run_pipeline.py` for a finite integrated run. Its modes are `linux`, `equal`, `static`, `cost`, `frozen`, `full`, and `nice`. Linux uses the dry controller without actuation. The five middle modes use `bpos`, and `nice` applies the full policy through Linux nice. Use ordinary administrator authentication for the BPF and nice conditions. The runner preserves commands, hashes, raw traces, exit codes, and cleanup evidence in a new directory. [Reproduction instructions](docs/REPRODUCE.md)

## Hypotheses and policy

- **H1 — adaptation:** measured-cost scheduling versus calibration-selected static weights.
- **H2 — live queue feedback:** full policy versus cost-only and cost plus calibration-selected frozen preference.
- **H3 — scheduler backend:** the same full policy through `sched_ext` versus Linux nice. Both adapters and all three regime comparisons are complete; the intervals do not establish a backend benefit.

For stage `i`, the full policy computes:

```text
x[i]       = (queued[i] + held[i]) / (capacity + 1)
correction = clamp(1 + x[i] - x[i+1], 0.5, 2.0), x[3] = 0
score[i]   = measured_compute_cost[i] * correction[i]
target[i]  = 0.05 + 0.85 * score[i] / sum(score)
```

Separate 100 ms time constants smooth the cost estimate and applied weights using actual elapsed time. Three integer weights sum to 3000. The controller reads measured compute consumption, not configured per-request operation counts. Queue occupancy, held work, application state, OS runnable state, and CPU service are separately recorded. Healthy idle periods retain learned costs; unhealthy or stale observations fall back to equal control. Publication freshness alone does not prove observation freshness.

The primary outcome is each run's mean unfinished-request area within fixed 1.5-second arrival-transition windows, in request·ms. Complete manifest coverage and drain are required before normal performance summaries are reported. Successful attachment, a changing weight vector, or one diagnostic run does not establish a performance benefit. Worker-only partial class switching and VM interference limit interpretation; weights are not absolute CPU reservations.

## Attribution and delivery

The scheduler is a modified educational derivative of Linux v6.17 [`scx_simple.bpf.c`](https://github.com/torvalds/linux/blob/v6.17/tools/sched_ext/scx_simple.bpf.c), attributed to Meta Platforms, Tejun Heo, and David Vernet under GPL-2.0. Rust userspace is MIT-licensed; see `LICENSE-USERSPACE`. Record AI assistance as required by the course and independently review the evidence.

The [recording script](output/presentation-script.md) gives the actual live terminal commands. The [hosted demo](https://backpressure-os-scheduler.brave-eel-2028.chatgpt.site) shows the policy and verified results. The recording opens in Drive when signed out. Instructor access to the private implementation still requires confirmation.
