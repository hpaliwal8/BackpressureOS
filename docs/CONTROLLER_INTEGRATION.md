# Controller integration: implementation and validation

**Current evidence:** [integration-002 and completed calibration-003](#november-30-current-binary-integration-and-calibration) below supersede the initial integration snapshot for the current benchmark binary. The implementation contract remains the same; M5 evaluation is running and has no verified performance conclusion yet.

The following initial integration-001 results are retained as historical evidence for their recorded executable hashes.

The seven normal trials in [integration-001](../results/m4/integration-001/)
completed all 2,400 requests and passed the full integration checks. Five BPF
trials recorded 53,818 consumed-weight events, with zero event drops and zero
task-storage failures. Separate abrupt-controller-death tests verified the
finite runner's worker-abort behavior for BPF and Linux nice. These are
integration results; they establish no adaptive performance benefit.

The [machine-readable summary](../results/m4-integration-summary.json) records
all 63 JSON receipt hashes, normal and fault outcomes, observation summaries,
phase service, and executable identities. Its raw-input hash checks match every
input hash in the seven integration analyses. All nine trials used identical
runtime binary hashes. This dated record describes the integration gate before
selection of calibrated static weights and frozen multipliers; calibration and
held-out paired evaluation require separate receipts.

## Implemented controller contract

The [controller](../crates/bpos-controller/src/main.rs) defaults to `--backend dry`.
`--backend bpos` publishes through the locked map protocol;
`--backend nice` applies per-thread priorities. Legacy `--publish` selects BPF.
The finite runner uses the following combinations:

| Runner mode | Policy | Backend | Worker scheduling |
|---|---|---|---|
| `linux` | full shadow calculation | dry | ordinary Linux, no SCHED_EXT enrollment |
| `equal` | equal weights | bpos | SCHED_EXT |
| `static` | configured fixed weights after qualification | bpos | SCHED_EXT |
| `cost` | measured service-cost adaptation | bpos | SCHED_EXT |
| `frozen` | cost adaptation with constant configured multipliers | bpos | SCHED_EXT |
| `full` | cost adaptation and current queue feedback | bpos | SCHED_EXT |
| `nice` | full | nice | ordinary Linux with per-worker nice updates |

Every bounded tick either uses a healthy observation from the current telemetry
file generation or applies equal weights `[1000,1000,1000]` immediately. That
fallback bypasses policy smoothing. The controller checks observation age
(default maximum 250 ms), source PID/start time/state, worker TID/start time/state,
and worker membership in the source process. It checks age again just before
actuation and records the time of that freshness decision. A changed file inode
is reopened.
New source identities or regressed counters reset the policy and its cumulative
counter baseline. Snapshot contention returns to the normal tick cadence.
[Telemetry details](TELEMETRY.md) describe the authoritative queue/state lock,
observation timestamps, ABI, and freshness tests.

`--static A,B,C` requires each integer in 150–2700 and a sum of 3000. The policy
returns that exact vector without smoothing. At the controller level, a new
generation first publishes equal weights and waits for a new completed
computation from every stage after establishing its baseline. Thus static means
fixed **on qualified healthy ticks**. Startup, unhealthy observations, process
identity failures, and terminal shutdown publish equal weights. The integration
trial verified `[750,1000,1250]` on all 928 healthy static ticks; startup and
fallback rows were equal. This vector was a functional test setting, not a
calibrated performance baseline.

`--frozen X,Y,Z` accepts finite multipliers in 0.5–2. Its multipliers remain
constant while service-cost estimation and weight smoothing continue to adapt.
The integration run used `[1,1,1.5]` and produced 402 distinct healthy output
vectors. That is the expected distinction between frozen multipliers and static
weights. Selection of calibrated multipliers was pending at this integration
snapshot.

On normal completion, the controller records a terminal equal-weight row,
withdraws the BPF publication or resets known live nice-controlled workers to
zero, flushes its CSV, and acknowledges the terminal telemetry generation. With
`--require-controller`, the benchmark requires that acknowledgment before
successful exit. SIGINT/SIGTERM initiate orderly controller cleanup; reset or
withdrawal errors are reported. SIGKILL cannot execute this cleanup.

## Linux nice conversion and identity checks

The adapter uses the matching Ubuntu 7.0.0-43.43 kernel's
`sched_prio_to_weight` table, copied into the controller. For requested stage
weight `w`, it selects the table entry nearest to `1024*w/1000` in logarithmic
weight distance. Weight 1000 therefore maps to nice 0. Discrete nice values
approximate relative weights; this conversion does not make fair scheduling
and the BPF virtual-time mechanism equivalent.

`setpriority(PRIO_PROCESS, tid, value)` targets only registered worker TIDs.
The controller verifies each TID's start time before updating and after
reading back the priority with errno-aware `getpriority`. When a worker
disappears during an update, its readback stays blank. Later controller ticks
check for a finished observation for that worker while applying the usual
freshness and fallback rules to surviving workers. The controller logs the
confirming observation. An exit unresolved after two maximum observer
periods fails the run. Integration analysis checks each nice request against
its stage weight and each available readback against the request. On a
membership change, departing live workers return to nice zero. Continuing
workers retain their priorities until the next requested update. Orderly
shutdown restores all remaining live workers. Raising priority, including restoring a positive nice value
to zero, requires the relevant privilege.

In `weights.csv`, `map_update_us` measures BPF publication only.
`backend_update_us` covers the full backend operation, including readback.

In the successful nice trial, every recorded actual priority matched its
request. Observed priorities ranged from −2 to +2 for A/C and −2 to +3 for B.
Worker identities and CPU 1 placement were recorded. All active worker policy
samples were ordinary Linux policy 0; Linux shadow likewise had no SCHED_EXT
worker samples and the system scheduler remained disabled. These are sampled
runtime checks plus explicit enrollment configuration, not continuous task-policy
tracing.

## Verified normal trials

All normal trials replayed the same manifest bytes:
`30e908d59312c96024e463185339a9d3fa1d42c0a899664a72d23cde18332023`.
The manifest offers 160 requests/s across three five-second cost cohorts, with
3,600,000 fixed operations per request and 2,400 requests total. Queue capacity
was eight; workers shared CPU 1 and control/observation ran on CPU 0. The
benchmark started arrivals after a 1.5 s preparation interval. The recorded
kernel was `7.0.0-43-generic` on ARM64.

| Mode | Healthy output vectors | Kernel events | Sampled interval with at least two `R` workers | Full integration |
|---|---:|---:|---:|---|
| [Linux shadow](../results/m4/integration-001/linux/integration.json) | 689 | not applicable | 85.56% | passed |
| [Equal](../results/m4/integration-001/equal/integration.json) | 1 | 9,495 | 96.95% | passed |
| [Static](../results/m4/integration-001/static/integration.json) | 1 | 11,605 | 97.29% | passed |
| [Cost](../results/m4/integration-001/cost/integration.json) | 430 | 11,791 | 98.47% | passed |
| [Frozen](../results/m4/integration-001/frozen/integration.json) | 402 | 10,902 | 95.01% | passed |
| [Full](../results/m4/integration-001/full/integration.json) | 907 | 10,025 | 99.50% | passed |
| [Nice](../results/m4/integration-001/nice/integration.json) | 912 | not applicable | 99.59% | passed |

The [integration analyzer](../scripts/analyze_integration.py) matches every
normal BPF-consumed epoch, vector, and publication timestamp to its controller
publication, allowing read/write overlap at the atomic boundary. It checks the
actual worker TID/stage/CPU, freshness reason, effective weight, and diagnostic
counter completeness. All 53,818 captured normal-run events used reason 0
(valid publication). Equal weights published by a controller health fallback
are still valid publications and therefore also use reason 0. Initial absence
and final withdrawal are permitted by the analyzer but were not observed in
these worker-event traces. The independent [M1/M2 protocol](WEIGHT_PUBLICATION.md)
contains the publication fault and expiry validation.

Each normal run verified all planned arrivals and completions, final terminal
acknowledgment, positive cumulative CPU and runnable-delay growth for every
stage, orderly process exits, disabled scheduler after exit, and no remaining
project pins. All seven reached three simultaneously sampled `R` workers.
Some startup observations were unhealthy, and several runs recorded
`worker_wrong_process` during final worker exit; those ticks used equal
fallback. The static invariant applies to `health=healthy`, not those rows.

## What the phase-service evidence shows

For the full-policy trial, the captured observations and kernel events give:

| Arrival-clock interval | Worker CPU share A/B/C | Runtime-weighted mean effective weight A/B/C |
|---|---|---|
| 0–5 s | 22.51% / 33.25% / 44.24% | 678.1 / 998.6 / 1329.3 |
| 5–10 s | 38.80% / 24.84% / 36.36% | 1234.6 / 775.1 / 1112.8 |
| 10–18.701 s, including drain | 36.20% / 38.08% / 25.72% | 1115.3 / 1203.9 / 806.9 |

The effective-weight means are computed separately over each stage's recorded
run intervals, so their sum need not be 3000. CPU shares use interpolated
cumulative thread CPU accounting; kernel run durations use elapsed monotonic
time and are a distinct measurement. These data demonstrate changing live
controls and measured service under contention. They do not establish that
feedback caused the service differences or improved completion latency.

Cohorts reach the workers after their intended-arrival boundary. In this full
trial, phase 1 reached A/B/C about 1.198/1.249/1.279 s after its boundary;
phase 2 arrived about 2.422/2.466/2.489 s late. Each stage therefore processed
mixed backlog during parts of these arrival-clock intervals. Queue blocking
also changes runnable demand. Ideal normalized weights are consequently not an
acceptance target for pipeline CPU shares. The continuously runnable M2 probe
is the separate allocation-response test.

The full trial recorded approximately 6.212/6.215/6.267 s of observed CPU growth
and 12.413/12.403/12.298 s of runnable-delay growth for A/B/C. Queue maxima,
full/occupied dwell, and worker-state dwell are included in every integration
JSON. Dwell uses zero-order hold between observations and is not exact
transition timing. `/proc` schedstat counters are sampled unlocked and may lag
task updates. This kernel collected positive runnable-delay deltas with
`sched_schedstats=0`; that setting alone does not imply absent collection.

## Controller and observer timing diagnostics

| Mode | Controller CPU, ms | Backend update p99, µs | Observation duration p99, µs | Tick gap p99, ms |
|---|---:|---:|---:|---:|
| Linux shadow | 113.384 | 0.375 | 247.402 | 21.366 |
| Equal | 119.648 | 18.923 | 216.087 | 21.257 |
| Static | 113.821 | 19.539 | 197.527 | 21.012 |
| Cost | 114.140 | 20.478 | 226.686 | 21.339 |
| Frozen | 121.959 | 21.087 | 268.703 | 21.223 |
| Full | 110.620 | 19.829 | 269.730 | 21.157 |
| Nice | 172.942 | 198.875 | 255.261 | 21.566 |

These are single-run diagnostics, with p50/p95/p99 and maxima preserved in the
JSON. Controller CPU includes startup and cleanup; backend time includes
readback/identity work where applicable. BPF event emission was enabled in the
five custom-scheduler trials. This table does not isolate total BPF overhead or
provide repeated uncertainty estimates. Diagnostics-on/off and callback CPU
profiling require separate matched measurements.

## Abrupt controller death and watchdog evidence

The finite runner checks child status on its approximately 50 ms monitoring
loop. Unexpected controller exit aborts the source first, then stops the loader
and removes owned telemetry. This stops nice-controlled workers rather than
leaving living workers with their last priority. The watchdog depends on the
runner remaining alive and scheduled; it is not a system-wide nice lease.

| Intentional test | Controller / benchmark exit | Completed before abort | Kill to recorded error observation | Final scheduler |
|---|---|---:|---:|---|
| [BPF full](../results/m4/integration-001/fault-full/fault-verification.json) | −9 / −2 | 136/2400 | 50.342 ms | disabled, no pins |
| [Linux nice](../results/m4/integration-001/fault-nice/fault-verification.json) | −9 / −2 | 133/2400 | 50.356 ms | disabled, no pins |

Both tests killed a controller after it had produced unequal healthy weights.
They required no cleanup escalation and recorded no cleanup errors. Their
original `verification.json` files deliberately remain `passed=false` and
`cleanup_passed=false`, because successful lifecycle cleanup requires zero child
exit statuses. The separate fault receipts pass the expected-abort test. Both
traces are incomplete and have null primary/secondary performance metrics.
The measured 50 ms intervals stop at the recorded error observation; they are
neither total cleanup latency nor a worst-case guarantee.

BPF expiry is independent: a future running callback falls back to equal when
the saved publication is older than 250 ms. A currently running interval keeps
the weight captured at its start. The watchdog fault tests stopped workers
before that expiry interval and therefore do not reverify it. Linux nice has no
corresponding automatic expiration. Orderly reset, finite-run abortion, and
kernel publication expiry must remain separate claims.

## November 30: current-binary integration and calibration

After the terminal CPU-counter race described in
[the validation record](VALIDATION.md#november-30-m3-revalidation-after-terminal-accounting-fix),
all seven modes were rerun in
[integration-002](../results/m4-integration-002/verification.json).
Every normal run completed 2,400 requests, passed the full integration gate,
recorded monotonic per-stage counters, acknowledged terminal cleanup, and left
the scheduler disabled with no project pins. Both controller-kill watchdog tests
also passed their separate expected-abort checks. Their original lifecycle
receipts remain failed and their performance summaries remain null.

| Mode | Healthy output vectors | Kernel events | Observer thread CPU, ms |
|---|---:|---:|---:|
| Linux shadow | 668 | not applicable | 137.043 |
| Equal | 1 | 9,137 | 136.305 |
| Static | 1 | 11,616 | 145.671 |
| Cost | 364 | 11,689 | 147.720 |
| Frozen | 282 | 11,328 | 134.547 |
| Full | 896 | 9,833 | 133.995 |
| Nice | 907 | not applicable | 150.688 |

All **53,603** BPF-consumed events matched controller publications and actual
worker attribution, with zero dropped events and task-storage failures. The
current static integration run used `[750,1000,1250]` on its 925 healthy ticks;
frozen integration used `[1,1,1.5]`. These are the functional integration
settings. The subsequently selected calibration settings below were exercised
in separate calibration runs, whose kernel ring diagnostics were disabled.

The new terminal observer accounting records thread CPU through observation-log
`sync_data`, including acquisition, publication, serialization and wakeups. It
excludes initial affinity setup and the final accounting print. The seven
observer CPU fractions were 0.667–0.751% of their measured observer wall
intervals, including startup and drain. These values complement acquisition
duration; they do not isolate total scheduler overhead. Matched overhead
analysis is part of the active M5 work.

The [current summary](../results/m4-integration-002/summary.json) hashes all
65 integration JSON receipts, rechecks the integration raw inputs, and links the
calibration and current backend evidence. All nine integration runs and all 48
calibration runs match the same four runtime binary hashes; those hashes also
match the current files. The BPF object and loader match the successful
[current M1 publication](../results/current-backend-001/publication/verification.json)
and [three M2 allocation repetitions](../results/current-backend-001/steps/verification.json).
The earlier integration-001 and failed calibration-002 remain preserved.

[Calibration-003](../results/m4-calibration-003/campaign-status.json) completed
**48/48** runs: four static and four frozen candidates, each in two blocks and
three regimes. Its [strict selection receipt](../results/m4-calibration-003/selected-constants.json)
selected static **`600,900,1500`** and frozen **`1,1,1.25`**. For each family, the
prespecified score is the arithmetic mean of six within-block/regime primary
area ratios to that family's index-zero reference. Blocks and regimes receive
equal weight; exact fractions determine ordering, with candidate index breaking
ties. Selected scores were **0.989439999** and **0.985420650**, respectively.
The [complete score table](../results/m4-calibration-003/selected-constants.md)
and [current validation entry](VALIDATION.md#november-30-current-m4-integration-and-completed-calibration)
record all candidates.

The frozen choice multiplies stage C's measured-cost score by 1.25 before
normalization and smoothing: a constant **25% score bias**, with continuing cost
adaptation. It is not a 25% CPU-share or latency guarantee. Static remains exact
on qualified healthy ticks, with the same equal startup/fallback contract.
Selection identifies the best tested candidate under this calibration rule;
it establishes neither global optimality nor held-out performance benefit.
Calibration used separate three-second cohorts with 10% arrival jitter and
40/105/160 requests per second. Its 831 recorded input hashes were rechecked,
and planned constants, work, binaries and runner source matched every run.
No repeatability-pilot or held-out outcomes were used for this selection.

## Reproduce a finite integration trial

Use ordinary sudo authentication for BPF and nice trials, with a new output
name for each run. The runner checks that the scheduler is disabled and that
project pins are absent before attaching. [Reproduction instructions](REPRODUCE.md)

```bash
sudo /usr/bin/python3 /home/vboxuser/BackpressureOS/scripts/run_pipeline.py \
  --manifest /home/vboxuser/BackpressureOS/results/m4-integration-002/full/manifest.csv \
  --output /home/vboxuser/BackpressureOS/results/m4/NEW-FULL \
  --mode full --capacity 8 --worker-cpu 1 --control-cpu 0 --timeout 90 \
  --static 600,900,1500 --frozen 1,1,1.25 --diagnostics

/usr/bin/python3 /home/vboxuser/BackpressureOS/scripts/analyze_integration.py \
  --run /home/vboxuser/BackpressureOS/results/m4/NEW-FULL \
  --output /home/vboxuser/BackpressureOS/results/NEW-FULL-integration.json
```

For the other modes, change `--mode` and use a separate output directory.
`--diagnostics` records kernel events only when a BPF loader is used. A fault
trial adds `--kill-controller-after-ms 2500`; its run command is expected to
fail and its incomplete trace must be assessed as a fault test. Preserve the
original receipts and raw CSVs. The selected calibration constants above are frozen separately from the evaluation
plan. Integration replays remain functional checks rather than held-out estimates.
