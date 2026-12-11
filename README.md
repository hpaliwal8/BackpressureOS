# BackpressureOS — Rust userspace + C/eBPF scheduler

**Stony Brook University · CSE 506 · Fall 2026**

A research prototype studying adaptive CPU allocation in a lossless, three-stage pipeline with moving processing costs. A Rust benchmark and controller use a C/eBPF `sched_ext` scheduler loaded through Rust `libbpf-rs`.

The December 10–11 VM replication tested the updated controller across 630 fresh runs and all 15 planned comparisons. At 105 requests/s, adding live queue feedback to cost alone increased unfinished-request area by 18,732 request-ms on average (unadjusted 95% interval +1,571 to +43,301). The other 14 primary intervals included zero. [December results](results/vm-reevaluation-20261210-RpyVrITt/summary.md) · [Interactive diagrams](https://backpressure-os-scheduler.brave-eel-2028.chatgpt.site)

Evaluation-003 ran all 630 planned workloads on the recorded ARM64 VM. The December 4 freshness recheck accepted 629 runs and withheld the quiet full-versus-frozen comparison. The other 14 estimates match the November 30 analysis, and each unadjusted 95% interval includes zero. The available evidence leaves the adaptive-policy benefit unestablished. [Recheck](results/review-fixes-20261204-jMot0g/archived-evaluation-recheck.json) · [November 30 analysis](results/m5-evaluation-003/analysis/analysis.json) · [Reproduction instructions](docs/REPRODUCE.md)

## Verified evidence and remaining work

| Gate | Current evidence | What it establishes |
|---|---|---|
| M0 | [Baseline receipt](results/m0/20261130T082307Z/verification.json) | Development and kernel baseline; historical build identity is retained. |
| M1 | [Post-reboot publication evidence](results/post-reboot-backend-001/publication/verification.json) | Coherent publication and fault/expiry checks passed again. Earlier stress evidence is retained. |
| M2 | [Post-reboot clean allocation repeat](results/post-reboot-backend-002/steps/verification.json), [plot](results/post-reboot-backend-002/steps/cpu-share.png), [reanalysis](results/post-reboot-backend-002/steps/reanalysis.json) | All three trials passed unchanged gates; worst settled share error 0.415108 percentage points. The earlier post-reboot failure remains preserved. |
| M3 | [Correctness suite](results/m3/correctness-004/verification.json), [regime pilot](results/m3/pilot-002/report.md) | Replay identity, clipped finite-trace analysis, observation freshness, restart/fault handling, monotonic counters, and measured contention. |
| M4 | [Integration summary](results/m4-integration-002/summary.json), [calibration selection](results/m4-calibration-003/selected-constants.md) | Seven normal configurations and two controller-fault cases passed. All 48 calibration runs passed before selection. |
| M5 | [December verification](results/vm-reevaluation-20261210-RpyVrITt/verification.json), [paired effects](results/vm-reevaluation-20261210-RpyVrITt/evaluation/analysis/paired-effects.csv) | All 630 runs and 15 comparisons passed on the updated build. The middle load showed a higher unfinished-request score for full versus cost alone. |
| M6 | [Report build](output/final-report/build-final-002/verification.json), [independent review](results/study-004/report-independent-review.json), [live rehearsal](results/demo/rehearsal-001/verification.json), [runbook](docs/DEMO_RUNBOOK.md) | Five US Letter pages and all-page agent review passed; rehearsal completed 1,500 requests/full integration/cleanup in 17.76 s. Actual Zoom, user review, access, and submission remain pending. |

The November 30 local delivery package preserves the original analysis and
reviewed report. Its generated `raw-evidence.tar.gz` is a local artifact with
a recorded SHA-256. Individual evidence files are under `results/`.
[Delivery receipt](output/final-delivery-001/DELIVERY_STATUS.json) · [Package checksums](output/final-delivery-001/SHA256SUMS)

Calibration selected static weights **600,900,1500** and frozen cost multipliers **1,1,1.25** from the prespecified candidate sets. The latter multiplies stage C's measured-cost score by 1.25; it does not promise a CPU share. Selection used calibration data only and does not establish held-out benefit or global optimality. Earlier failures remain evidence: calibration-002 exposed a terminal counter race, fixed by reading final OS counters under the authoritative state lock. Fault runs and failed attempts are engineering validation, not performance samples.

Earlier evaluation-001/002 history includes a [nice lifecycle analysis amendment](results/m5-evaluation-002/amendment-verification.json) and a [supervisor interruption](results/study-002/supervisor-interruption.json). Those attempts and their two block-6 pauses remain documented. The later reboot invalidated required run-190 evidence; evaluation-003 restarts the whole study, without selecting runs by outcome or combining the old prefix with new results.

The first post-reboot allocation series failed its strict settled-weight freshness gate: a 264.598 ms publication gap produced 15 expired reads. Concurrent package installation may have contributed, but causation is unproven. The [diagnosis](results/post-reboot-backend-001/steps-failure-diagnosis.json) and all original trials remain; the later clean repeat reran all three trials without changing criteria.

The completed results are available as [paired-effect tables](results/m5-evaluation-003/analysis/paired-effects.csv), [effect figure](results/m5-evaluation-003/report-figures/paired-percentage-effects.pdf), [latency CDFs](results/m5-evaluation-003/latency-distributions/latency-cdfs.pdf), [diagnostics](results/m5-evaluation-003/diagnostics/diagnostics.json), and the [predefined first-block trace](results/m5-evaluation-003/pipeline-trace/pipeline-trace.pdf). CDFs average whole-run empirical distributions; the trace is descriptive, not a selected winning run. The [overhead analysis](results/m5-overhead-001/analysis/analysis.json) preserves instrumentation limits. Bootstrap intervals are unadjusted and VM-specific; requests within a run are not independent replicates.

A [read-only GitHub connector check](results/m6-access-check-001/verification.json) returned 404 and did not establish private-repository or instructor access. This does not prove the repository is absent. No sharing or publication changes were made; a real accessible Zoom recording and user review are still required.

## Build and finite smoke

Use the Linux VM checkout, with guest CPUs 0 and 1 available. Keep the current runtime artifacts frozen. Recovery validation runs serially before the fresh study; **do not overlap builds, smoke, or rehearsals with evaluation execution**. The build commands below are for a later reproduction after the frozen study finishes. Open `BackpressureOS.code-workspace` in VS Code, using Remote SSH from another operating system if needed.

```bash
cd /home/vboxuser/BackpressureOS
export LINUX_TREE=/home/vboxuser/linux-7.0.0-43.43
make build bpf loader
make test
make lint
make smoke
```

`make smoke` uses an ordinary user, a newly generated fixed-work manifest, and the finite `linux` condition. It creates a unique directory under `results/smoke/`, runs the benchmark/controller with a timeout, and preserves verification and analysis receipts. It performs no implicit build. All five evidence artifacts must exist: benchmark, controller, weight probe, loader, and BPF object; even the Linux runner hashes these build inputs. The [post-reboot smoke](results/smoke/run-20261130T173257Z-ZiEcui/run/verification.json) and its [integration analysis](results/smoke/run-20261130T173257Z-ZiEcui/integration.json) passed with clean teardown. That Linux check does not establish post-reboot BPF behavior or a performance benefit.

See the reproduction instructions for build prerequisites, recorded artifact hashes, authenticated sudo commands, and analysis recipes. [REPRODUCE.md](docs/REPRODUCE.md)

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

The [demo runbook](docs/DEMO_RUNBOOK.md) describes a later real recording and optional finite terminal capture. Current work remains local: no remote publication or submission is implied. Preserve raw evidence and failed attempts alongside the final reproducible report.
