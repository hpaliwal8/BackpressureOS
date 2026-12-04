# Validation record — November 13, 2026

**The November 13 custom-callback milestone passed inside the ARM64 Ubuntu VM.**
This establishes compilation, verifier acceptance, attachment, worker enrollment,
custom callback execution, and clean detachment. It does not establish a
performance improvement or correct CPU allocation under changing weights.

## Verified environment

- Ubuntu 26.04.1 LTS, `aarch64`, six guest vCPUs.
- Running kernel: `7.0.0-43-generic`; sched_ext, BTF and bpffs present.
- Matching Ubuntu source package: `linux-source-7.0.0=7.0.0-43.43`.
  The source Makefile identifies upstream `7.0.14` plus Ubuntu patches.
- Source tree: `/home/vboxuser/linux` points to `linux-7.0.0-43.43`.
- Rust/Cargo 1.100.0; Clang/LLD 21.1.8; bpftool 7.7.0; libbpf-rs 0.27.2.
- Powered-off VirtualBox checkpoint: `pre-nov13-kernel-validation`,
  UUID `0be71695-a260-4414-9b50-e95ad87b511c`.

## Observed results

| Check | Result |
|---|---|
| Release workspace build | Passed |
| Workspace unit tests | 9 passed, 0 failed |
| Userspace smoke run | All 75 requests completed; telemetry/controller CSVs written |
| Stock `scx_simple` | Enabled with `ops=simple`; counters increased; clean exit code 0 |
| Custom BPF and Rust loader builds | Passed |
| Custom scheduler | `state=enabled`, `ops=bpos` |
| Worker enrollment | All three stages registered real TIDs under `SCHED_EXT` |
| Final captured run (`custom-03`) | 12 enqueue callbacks, 233 running callbacks; 75/75 requests completed |
| Trace evidence | Five `BackpressureOS enqueue callback` messages |
| Custom loader cleanup | Exit code 0; scheduler disabled; no project pins remaining |

An earlier successful run (`custom-02`) recorded 22 enqueue and 223 running
callbacks and also detached cleanly. Counter totals vary with timing.

The final run began at `2026-11-13T06:35:54Z` (1:35 AM EST). See:

- [Actual VM screenshot](../results/nov13/milestone-live.png).
- [Final verification receipt](../results/nov13/custom-03/verification.json).
- [Loader log](../results/nov13/custom-03/loader.log),
  [worker log](../results/nov13/custom-03/benchmark.log), and
  [raw trace](../results/nov13/custom-03/trace.log).
- [Conventional Linux baseline](../results/nov13/custom-03/baseline_requests.csv)
  and [custom run](../results/nov13/custom-03/custom_requests.csv).

Both finite workloads use 75 requests, 25 per phase, 90 requests/s, capacity 8,
workers on CPUs 1–2, and the generator on CPU 0. These are functional checks
with equal initial weights, not a controlled performance experiment.
Calibration is performed separately for each invocation.

## Fixes required

- Moved Cargo `exclude` and `default-members` into `[workspace]`, allowing the
  separate loader project to build.
- Used Linux 7.0's `scx_bpf_task_set_dsq_vtime()` for both task-vtime writes.
- Read the stage-map index once with `READ_ONCE` and checked that same value
  before indexing the weights. The original reread failed the BPF verifier.
- Kept libbpf warnings/errors visible; `BPOS_LIBBPF_DEBUG=1` enables details.
- Canonicalized the kernel-source path and selected the installed bpftool in the
  build script. Installed the missing Rust toolchain and LLD in the VM.

The live snapshot stalled and cancellation left the guest suspended. The VM was
restarted and a powered-off checkpoint saved before any custom scheduler load.
A fresh kernel-source extraction passed its package checksum; builds and tests
were repeated after recovery. The failed verifier attempt is retained in
`results/nov13/custom-01` and `results/nov13/verifier-first.log`.

## Repeat the finite check

Inside the VM, with CPUs 0, 1, and 2 available:

```bash
cd ~/BackpressureOS
export LINUX_TREE="$HOME/linux"
cargo build --release --workspace
cargo test --workspace
make bpf
make loader
sudo python3 scripts/milestone.py \
  --output "results/nov13/run-$(date -u +%Y%m%dT%H%M%SZ)" --hold-seconds 30
```

The output directory must be new. The runner refuses to replace an existing
scheduler or project pins, captures a baseline and custom run, and detaches on
exit. `scripts/milestone-status.sh` displays live state alongside the chosen
run's logs. The VM is left with its ordinary Linux scheduler.

## Still unverified as of November 13

Live controller map publishing, CPU-share response to weight steps, H1/H2
performance hypotheses, overhead, and the H3 `nice` adapter remain future work.
Other kernels and architectures have not been runtime-validated. The original
November 12 artifact was uncompiled; this record supersedes that initial status
for the verified VM only.

## November 30 M0–M2 continuation

**M0, M1, and M2 passed on the recorded VM.** The current checkout implements
coherent live publication and demonstrates reproducible weight-to-CPU-service
response. This is mechanism validation with independent busy workers, not an
adaptive pipeline performance result. M3–M6 remain open.

The clean starting revision was `b806fcc` (`main`); its implementation ancestry
remains `b2959cd`. Work continued locally on `dev/coherent-weight-publication`.
Uncommitted run sources are identified by each run's `source.diff`,
`source-sha256.json`, and `source.tar.gz`; binaries have separate SHA-256 lists.
The final [source audit](../results/weight-step/run-final/source-audit.json)
confirms that compiled sources, the analyzer, and binaries still match those
tested, and that all November 13 evidence is unchanged. Documentation was
updated afterward. Process-list connection-token arguments were redacted from
environment logs; the runner now records executable names without arguments.
The original runner is retained in each source archive. Measurement CSVs are unchanged.
Nothing was pushed or shared externally.

### M0: recovered development baseline

The current host matches the recorded ARM64, six-vCPU VM, kernel
`7.0.0-43-generic`, matching source symlink, Rust/Cargo 1.100.0,
Clang/LLD 21.1.8, and bpftool 7.7.0. Allowed CPUs were 0–5. Initial worktree
was clean, sched_ext disabled, and no project processes were running.
Root access was initially unavailable; the user enabled noninteractive sudo
for the two finite Python validation runners before privileged work proceeded.

- [M0 receipt](../results/m0/20261130T082307Z/verification.json),
  [commands](../results/m0/20261130T082307Z/commands.json), and
  [environment](../results/m0/20261130T082307Z/environment.json).
- All nine original tests, workspace release build, BPF build, and loader build
  passed before implementation changes.
- The [fresh original callback run](../results/m0/20261130T082307Z/callback/verification.json)
  completed 75 unique IDs under each scheduler, with three registered workers,
  3 enqueue and 232 running callbacks. Loader exit was 0, scheduler disabled,
  and both project pins absent afterward.
- This still uses independent work calibration and an underloaded pipeline.
  Its latency numbers are not a controlled scheduler comparison.

### M1: publication and failure checks

The map is now a 32-byte array value with a BTF spin lock, presence flag, and
24-byte epoch/weight/time payload. Userspace uses `BPF_F_LOCK`; BPF snapshots
all fields under the same lock. See [the protocol and synchronization argument](WEIGHT_PUBLICATION.md).
All three weights must satisfy bounds and sum to 3000. The controller uses
this publisher API; its full adaptive pipeline flow is not yet verified.

| Publication run | Alternating stress writes | All kernel execution records | Mixed tuples / dropped records | Result |
|---|---:|---:|---|---|
| [run-001](../results/m1/run-001/verification.json) | 25,857 | 6,306 | 0 / 0 | Pass |
| [run-002](../results/m1/run-002/verification.json) | 19,283 | 5,857 | 0 / 0 | Pass |
| [final build](../results/m1/run-final/verification.json) | 26,332 | 6,119 | 0 / 0 | Pass |

Every consumed tuple is checked against the exact epoch, vector, timestamp,
and presence flag published by userspace. Both unequal vectors were consumed
by all three stages. Invalid low/high weights, bad sums, zero/future/stale
publication times, absent publication, missing TID registrations, and invalid
stage indices all selected equal fallback in their measured windows. Valid
boundary weights `[2700,150,150]` were accepted. A missing array element itself
is structurally impossible; explicit withdrawal tests missing publication.

In the final run, the first stale read after a single unequal publication was
at **250.291 ms**. Expiry is evaluated on reads, with the saved weight retained
for each execution until stopping; this does not establish timer-driven expiry
without callbacks or healthy observation data.

The loader now guards owned pins across error paths and handles SIGINT/SIGTERM.
A deliberately interrupted run is preserved as a **failed workload receipt**, not
silently excluded: [raw interrupted run](../results/m1/cleanup-interrupt-001/verification.json).
The [fault-check receipt](../results/m1/cleanup-interrupt-001/fault-check.json)
confirms expected failure, loader exit 0, disabled scheduler, no forced kills,
and no pins after cleanup.

### M2: measured CPU allocation

The independent Rust `weight-probe` uses three busy workers on guest CPU 1;
publisher, loader, and monitor run on CPU 0. There are no pipeline queues.
CPU service comes from each worker's POSIX thread CPU clock, sampled around
20 ms from the monitor. Workers do not log, sleep, or sample inside their loops.

Settings were written before each series: three repetitions, five seconds per
phase, first second excluded, five-percentage-point absolute tolerance, and
at least 80% aggregate guest-CPU utilization in each settled interval. A
separate 1.5-second phase publishes unequal weights once and checks expiry.
Every trial has its own loader and worker lifetime. No tolerance was loosened.

Final series, measured **A / B / C CPU share (%)**:

| Repetition | Equal before | Favor A | Favor B | Equal after |
|---|---|---|---|---|
| 1 | 33.35 / 33.33 / 33.32 | 49.69 / 25.17 / 25.14 | 25.00 / 50.00 / 25.00 | 33.30 / 33.33 / 33.38 |
| 2 | 33.33 / 33.34 / 33.33 | 49.75 / 25.12 / 25.13 | 25.27 / 49.48 / 25.25 | 33.38 / 33.44 / 33.18 |
| 3 | 33.34 / 33.31 / 33.35 | 49.58 / 25.18 / 25.24 | 25.07 / 49.82 / 25.11 | 33.19 / 33.38 / 33.44 |

Targets were 33⅓% each, 50/25/25%, 25/50/25%, and 33⅓% each.
The worst absolute error was **0.518 percentage points**. All sampled settled
workers were runnable, on the designated CPU, and under policy 7; corresponding
kernel stopping events remained runnable. Attachment held throughout. There
were no trace drops or storage failures. All three trials exited and detached
cleanly. First stale reads in their expiry phases were at **250.265, 250.748,
and 250.303 ms**, with equal fallback afterward for every stage.

The earlier [three-repetition series](../results/weight-step/run-001/verification.json)
also passed; its worst error was 0.894 percentage points. It is retained with
its own source archive. Final-build trials repeated the same criteria after
map-type validation and cleanup/lint changes; neither series was selected by
performance outcome.

- [Final protocol](../results/weight-step/run-final/protocol.json),
  [pass/fail and cleanup receipt](../results/weight-step/run-final/verification.json),
  and [settled share CSV](../results/weight-step/run-final/settled-shares.csv).
- [Time-series plot](../results/weight-step/run-final/cpu-allocation.png)
  uses 250 ms CPU-time bins for display. Receipt calculations use the full
  four-second settled interval and interpolation between ~20 ms raw samples.
- Each `trial-*` directory contains `publications.csv`, `kernel.csv`,
  `cpu_samples.csv`, `workers.csv`, `phases.csv`, `state.jsonl`, logs,
  `analysis.json`, and `verification.json`.
- [Regenerated analysis](../results/weight-step/run-final/reanalysis.json)
  and [plot environment](../results/weight-step/run-final/plot-requirements.txt).

The dispatch trace distinguishes custom-enqueue runs from executions with no
preceding custom enqueue. In the final series, custom runs were assigned
1 ms, but median actual durations were about **1.994 ms**. Other executions
included 20 ms assigned slices and carried-over slices. Runtime charging uses
observed elapsed duration; neither callback counts nor assigned slices alone
establish actual runtime. No inference is made about every kernel idle path.

### Validation scope and next gates

The final [build/check logs](../results/m1/build-final/commands.json) record
10 passing Rust tests, 6 passing Python evidence-analysis tests, workspace and
loader Clippy with warnings denied, and release/BPF/loader builds. Analysis
regressions deliberately corrupt a tuple, remove an event or phase, and change
an effective weight; each is rejected. Earlier lint failures are retained under
`results/m1/build-001` and `build-002`; they were corrected before the final series.

Implemented and verified here: publication coherence, defensive fallback,
independent-worker allocation response, and ordinary/fault-run cleanup on this
specific VM. Implemented but not validated end-to-end: the adaptive controller's
use of the new publisher in the full pipeline.

Still required by M3–M6: fixed-work replay and manifest identity, ARM64 telemetry
snapshot audit, observation-health fault injection, pipeline runnable/queue
instrumentation, metric completeness tests, calibrated static/frozen controls,
Linux nice adapter, overhead assessment, paired H1–H3 evaluation, final report,
and actual demo with user review. A fresh map timestamp remains insufficient
proof of healthy observations. VM interference and enabled diagnostics limit
generalization; these results do not demonstrate throughput or latency benefit.

## November 30: M3 replay and observation validation

Fixed-work replay, observation-health faults, lifecycle behavior, finite-trace
metrics and diagnostic workload regimes were verified on the ARM64 VM. The
[correctness suite](../results/m3/correctness-002/verification.json) passed all
nine cases, and the [pilot suite](../results/m3/pilot-001/verification.json)
passed all three regimes. Both preserve source archives, binary/source hashes,
commands, exits and raw CSV evidence; binaries were unchanged during execution.
These suites use a dry controller under Linux. M4 integration and M5–M6
evaluation/report/demo gates remain open in this record.

The manifest fixes every intended arrival and per-request stage operation
count, with equal total work across rotating cohorts. The replay pair consumed
the same SHA-256 manifest and each drained all 270 requests. Five-second phases
in the pilot support nonoverlapping 1.5-second transition windows. The analyzer
checks full coverage against the manifest, clips every request lifetime at
window boundaries using integer nanoseconds, and verifies the full-drain
identity against an independent event sweep. The [23-test
log](../results/m3/python-validation-001/tests.log) includes a third midpoint
occupancy calculation, carry-in/out, exact boundaries, hash/work/schedule
changes, duplicates, unknown IDs, missing requests and truncated prefixes.

Fresh observation evidence retains learned costs during idle periods even
when computation samples exceed the 250 ms observation TTL. Output-blocked
workers remain valid observations. Freezing the observer while its timer
continues, stopping the whole source with SIGSTOP, killing the source, replacing
its shared-memory inode and restarting the controller all exercised explicit
fallback or cold-start behavior. The first due equal-weight ticks were
6.89 ms after observer expiry, and 7.42 / 8.34 / 5.21 ms after the
pause / kill / restart fault deadlines; every due tick was equal and within
the prespecified 20 ms cadence gate. Normal runs required a terminal
acknowledgement after controller cleanup. All owned processes and mappings were
cleaned up without forced kills.

Both killed-source journals retained all 240 scheduled arrivals, with only
three and two completions respectively. They remain explicitly **incomplete**,
with null primary and secondary performance summaries. A passing fault check
does not make an aborted workload a successful performance run.

The first attempt,
[correctness-001](../results/m3/correctness-001/verification.json), remains a
failed suite receipt: its source-restart assertion incorrectly required the
first nonzero-identity row to be `generation_reset`, rejecting an earlier
equal-weight `observation_unhealthy` startup row. The corrected assertion
requires an explicit reset before any healthy output and equal weights on
every preceding row; regression tests cover both valid startup and premature
adaptive output. The complete suite was rerun after this correction rather
than relabeling the first receipt.

The [telemetry protocol review](TELEMETRY.md) documents its ARM64 assumptions
and ordering argument. Telemetry ABI 3 uses aligned atomic payload and sequence fields with SeqCst
ordering and one serialized writer. Equal even sequence reads surround all
payload reads; the ordering argument assumes no 64-bit sequence wrap. The
[native Rust tests](../results/m3/build-001/tests.log) include concurrent
correlated-payload reads and mapped-inode replacement. Separate producer and
controller processes additionally join the exact observation timestamp and
run identity, three-stage frame consistency, queue/held state and cost sample
ages (at most 2 ns formatting tolerance). All intact-source joins passed.
Missing or partial producer groups are explicit failures; aborted-source join
reports are retained without treating missing evidence as a pass. The
producer log omits the snapshot's completed counter, so this join does not
infer it from stage-C computation counts.

The [pilot report](../results/m3/pilot-001/report.md) identifies queue-free
lower load at 40 requests/s, greater runnable competition at 105 requests/s,
and sustained queue buildup at 160 requests/s, all with 400,000 operations per
nominal millisecond and five-second phases. At least two workers were observed
in OS state R in 23.3% / 61.9% / 85.9% of snapshots; full queues appeared in
0 / 0 / 95.5%. All workers received CPU service and actual schedstat
runnable-delay counters advanced. `kernel.sched_schedstats` remained zero;
its value alone does not determine whether sched_info run-delay accounting is
available. Sampled queue dwell and finite VM observations do not establish
continuous runnable states, proportional CPU reservations, or a scheduling
performance benefit.

## November 30: M3 revalidation after terminal-accounting fix

The current M3 evidence is
[correctness-004](../results/m3/correctness-004/verification.json), which passed
all nine cases, and [pilot-002](../results/m3/pilot-002/verification.json), which
passed all three regimes. Both ran the corrected benchmark with unchanged
benchmark/controller hashes and clean owned-resource teardown. Earlier suites
above remain historical results for their recorded source snapshots.

Calibration campaign
[m4-calibration-002](../results/m4-calibration-002/plan.json) stopped at
`b02-quiet-static-1` after a genuine CPU-accounting regression. A worker sampled
its final `/proc` accounting outside the authoritative state mutex. The observer
could then publish a newer counter before the worker acquired the mutex and
overwrote it with the older terminal sample. Stage C's recorded CPU counter
fell by **19,417 ns**. The fix moves that terminal accounting read inside the
same mutex used by the observer. The failed campaign is preserved and cannot
be used to select calibrated constants; a fresh M4 calibration on the corrected
binary remains pending.

The [counter audit](../results/m3/counter-audit-001/verification.json) rechecks
`cpu_ns`, `runnable_delay_ns`, `count`, and `compute_cpu_ns` per generation and
stage. It detects that exact 19,417 ns negative control, while all intact sources
from correctness-003 pass. The subsequent complete correctness-004 and
pilot-002 suites include this as a normal gate, with **no clamping or numerical
tolerance**. They record no counter decreases. A new source generation may
reset its own counters; a terminal observation in the same generation may not.

[Correctness-003](../results/m3/correctness-003/verification.json) remains a
failed receipt for a separate validation-predicate error. Its killed source
already produced equal, unhealthy fallback 9.481 ms after the fault, but the
test ignored that early response and rejected the first post-TTL tick because
it occurred 20.116 ms after the TTL boundary. The corrected source-fault gate
requires the first equal/unhealthy response after the fault by
`fault + 250 ms + 20 ms`, and requires **every** row at or after `fault + 250 ms`
to remain equal/unhealthy until the planned recovery. Early identity-based
fallback therefore counts; stale adaptive output still fails. No numeric
threshold was relaxed. Frozen-observer expiry remains anchored to its last
fresh observation, so startup fallback cannot satisfy that test. Regression
tests cover early fallback, a response beyond the bound, and adaptive or falsely
healthy output at the deadline.

In correctness-004, observer-freeze fallback occurred 3.426 ms after expiry.
Source pause / kill / restart first fallback responses were
11.301 / 11.564 / 15.696 ms after the fault; every due row was equal/unhealthy.
The maximum recorded tick gap reached **34.749 ms** in this VM. Nominal 20 ms
control cadence is not a hard scheduling guarantee; cadence is reported
separately from the measured fallback response. Terminal acknowledgement,
restart/cold-start behavior, full intended-arrival preservation on aborts and
cross-process snapshot checks also passed the complete rerun.

The [updated pilot report](../results/m3/pilot-002/report.md) preserves the same
400,000-operation unit, 40 / 105 / 160 requests/s and five-second phases. At
least two workers were OS-R in 23.8% / 62.0% / 85.3% of snapshots. Full queues
appeared in 0 / 2.5% / 95.8%, and output blocking in 0 / 0 / 361 frames. Thus
the latest contended run occasionally fills its ingress queue; only the quiet
run is entirely queue-free. All requests drained, all worker CPU and runnable
delay counters advanced, and 29,004 cumulative-counter comparisons showed no
regression. These results close current M3 verification on this VM. M4's new
calibration and the M5–M6 performance, final-report and demonstration gates
remain open; the pilot does not establish an adaptive-policy benefit.

## November 30: current M4 integration and completed calibration

The current-binary M4 evidence is
[integration-002](../results/m4-integration-002/summary.json) and
[calibration-003](../results/m4-calibration-003/selected-constants.json).
This entry supersedes the pending-calibration status in the preceding M3 entry.
All seven normal modes completed 2,400 requests and passed full integration;
two intentional controller-kill tests passed their separate watchdog gates.
The aborted runs remain failed lifecycle receipts with incomplete traces and
null performance metrics. The earlier integration-001 and calibration-002
artifacts remain unchanged.

Five custom-scheduler runs recorded **53,603** kernel-consumed events:
9,137 equal, 11,616 static, 11,689 cost, 11,328 frozen and 9,833 full. Every
recorded tuple matched the controller's epoch, weights and publication time;
worker TID/stage/CPU attribution and effective-weight checks passed. Dropped
events and storage failures were zero. Linux shadow and nice stayed on ordinary
Linux scheduling in their runtime samples. Nice requests matched actual
per-thread readbacks. All normal runs acknowledged terminal cleanup, exited
normally and left the scheduler disabled with no project pins.

The functional integration settings were static `[750,1000,1250]` and frozen
`[1,1,1.5]`; static held its vector on all 925 healthy ticks. The selected
settings below were tested in separate calibration runs. Every current
integration run records final observer thread CPU through observation-log
`sync_data`: 133.995–150.688 ms, or 0.667–0.751% of the measured observer wall
interval. Initial affinity setup and the final accounting print are excluded.
These totals include publication and logging work that acquisition-duration
samples omit. Matched overhead analysis remains part of M5; these single-run
measurements do not establish negligible scheduler overhead.

The current backend was independently rerun in
[current-backend-001/publication](../results/current-backend-001/publication/verification.json)
and [current-backend-001/steps](../results/current-backend-001/steps/verification.json).
M1 passed with 25,541 publications and 6,101 recorded kernel events, including
the publication fault cases. All three M2 repetitions passed their original
five-percentage-point gate; their maximum settled CPU-share errors were
0.1795, 0.3110 and 0.2506 percentage points. The loader and BPF object hashes
match the current integration and calibration binary manifests.

Calibration-003 completed **48/48** planned runs: two blocks × three regimes ×
four candidates in each of the static and frozen families. It used fixed
operation manifests, three three-second cohorts, 10% arrival jitter, and
40/105/160 requests/s. The
[preserved plan](../results/m4-calibration-003/plan.json) has SHA-256
`4ced8e42b002f73f6e6fc802e7e21e9f065ead2eaeaee8727c241e7441d47905`.
The [strict selection report](../results/m4-calibration-003/selected-constants.md)
used only these calibration outcomes.

For each family, divide each run's primary 1.5 s transition-area statistic by
the same-block, same-regime index-zero reference. Minimize the arithmetic mean
of the six ratios, assigning equal weight to each block/regime cell. Exact
integer-derived fractions determine ranking; candidate index breaks ties.
Static and frozen use separate family references.

| Family | Candidate constant | Mean reference ratio | Selected |
|---|---|---:|---|
| Static | `1000,1000,1000` | 1.000000000 | |
| Static | `750,1000,1250` | 0.995880246 | |
| Static | `600,900,1500` | 0.989439999 | yes |
| Static | `1250,1000,750` | 1.009250540 | |
| Frozen | `1,1,1` | 1.000000000 | |
| Frozen | `1,1,1.25` | 0.985420650 | yes |
| Frozen | `1,1,1.5` | 1.013308910 | |
| Frozen | `1,1,2` | 1.103174044 | |

The selected static weights are **`600,900,1500`**. The selected frozen
multipliers are **`1,1,1.25`**: stage C receives a constant 25% multiplier on its
measured-cost score before normalization and smoothing, while cost estimation
continues. This is not a promised 25% CPU share or latency effect. These choices
are the best of the tested finite candidates under the stated calibration
rule, with only two blocks. They establish neither global optimality nor
held-out performance benefit. Per-regime outcomes varied; no pilot or held-out
outcome was used to select the constants.

The new summary hashes **65 integration JSON receipts** and independently
rechecks their referenced raw inputs plus **831 calibration input hashes**.
All nine integration runs, all 48 calibration runs and the current executable
files match these SHA-256 values:

| Runtime artifact | SHA-256 |
|---|---|
| `target/release/bpos-benchmark` | `2209a97fe0415718885486e442867da74a015e3933afd0bd54363cf50350b7e9` |
| `target/release/bpos-controller` | `0dfad10c1f41931a1e5d14b4eb6305d51b4ba2b04a43825b9ca58e42b7ea045c` |
| `crates/bpos-loader/target/release/bpos-loader` | `4449e0465930b69f959a4c61084c9937c7b670b62b4da4807d48d472db931e91` |
| `bpf/build/scx_bpos.bpf.o` | `c6b8eca1485358de28f3315585da896109a4af08baa981e37fcaf1cfe2aaa53d` |

The frozen plan, campaign status and selection receipt agree on the plan hash.
The selected receipt's seven runner-source hashes also match current files;
archived source hashes and raw analysis inputs are retained per run. Ordinary
calibration runs disabled ring-event diagnostics, so their publication
readbacks, runtime identity and lifecycle checks complement the separate
kernel-consumption integration tests rather than replacing them.

M3 is verified on the corrected benchmark, and M4's integration and calibration
gates are established. M5 is running through matched overhead analysis, a
separate repeatability pilot, sample-count freeze and held-out paired
comparisons. Its results are not yet verified. M6 remains a report/demo draft
pending final evidence, an actual recorded demonstration and review.

## November 30: M5 pause and analysis-only amendment

This entry supersedes the running-M5 status above. **M4 remains verified**:
[calibration-003](../results/m4-calibration-003/selected-constants.json) passed
48/48 planned runs and selected static weights `600,900,1500` and frozen
multipliers `1,1,1.25`. Those constants remain fixed. M5 and M6 remain open.

The held-out [evaluation-001 plan](../results/m5-evaluation-001/plan.json)
specified 630 workloads. Execution paused after **111 attempted workloads** at
`b06-queue_building-nice`. Its
[campaign stop receipt](../results/m5-evaluation-001/campaign-status.json)
retains 110 accepted records and that failed run ID; all 111 workload
directories remain. The final workload's
[lifecycle receipt](../results/m5-evaluation-001/runs/b06-queue_building-nice/verification.json)
passed, with successful cleanup, disabled scheduler, and no remaining pins.
Its [integration analysis](../results/m5-evaluation-001/runs/b06-queue_building-nice/integration.json)
failed the strict nice lifecycle check with
`nice_identity_or_readback_missing`, stage 0, epoch 1168. The analysis check was
identified as a lifecycle false positive; this does not retroactively turn
the original failed integration receipt into a pass.

**Analysis-only amendment evaluation-002 passed independent provenance review
and execution resumed at run 112, `b06-queue_building-full`.** Its
[verification receipt](../results/m5-evaluation-002/amendment-verification.json)
records all 111 attempted workloads physically copied and uniformly
revalidated, with raw hashes and completion metrics unchanged. It preserves
evaluation-001's raw data, plan, and original failed integration receipt.
The same 630 specifications, condition order, 30-block sample count, manifests,
selected constants, and runtime binaries remain. The new
[plan](../results/m5-evaluation-002/plan.json) SHA-256 is
`a96002cedfab4fd7fbd6a40caf1be00e108e3609f503602a43631a7a811c619a`.

The [uniform reanalysis audit](../results/m5-evaluation-001-analysis-amendment-001/summary.json)
records 111 passing amended integrations, one accepted lifecycle skip, zero
reruns, and no computed effect estimates. The corrected analysis accepts one
explicit backend liveness-check skip at a
corroborated worker exit: subsequent healthy frames establish that the same
worker finished its requests and its final computation preceded update
completion. It does not fabricate a missing priority readback. The amendment
records the old/new analyzer source identities and source-run provenance;
runtime behavior and performance metrics are unchanged. No held-out effect
estimates have been inspected; no workload is excluded or rerun. Independent
provenance review checked 2,299 raw-file hashes and all seven frozen helper
identities before resuming the 519 remaining workloads. Block 6
straddles the pause, which is an additional possible within-block temporal
confound; all 30 blocks stay in the primary analysis.

The pause and analysis correction are engineering validation. They establish
no performance benefit or negative performance effect. Final paired analysis,
uncertainty, overhead interpretation, report review, an actual Zoom recording,
and access checks remain pending. Do not rebuild the frozen runtime artifacts
or treat the pause as release of the evaluation freeze.

## November 30: second supervisor interruption, same evaluation plan

At 11:12:37 UTC, the unprivileged campaign supervisor's tool session returned
exit status **143** and that supervisor was gone. The signal source was not
independently logged; the status alone does not establish who terminated it.
The [interruption receipt](../results/study-002/supervisor-interruption.json)
records that the owned finite root runner for run 119, `b06-quiet-cost`,
completed normally with all child exit codes zero and successful cleanup. Its
[lifecycle receipt](../results/m5-evaluation-002/runs/b06-quiet-cost/verification.json)
passed. The missing
[integration receipt](../results/m5-evaluation-002/runs/b06-quiet-cost/integration.json)
was then generated with the same frozen validator and passed. Run 119 was
retained without rerunning its workload.

Execution resumed at run 120 under the **same evaluation-002 plan**, using the
detached finite supervisor recorded in
[study-003/launch.json](../results/study-003/launch.json) and
[execution.log](../results/study-003/execution.log). The recorded launch PID is
23915; it is an event identifier, not a guarantee that a future process with
that PID is the same owner. No analysis, design, sample-count, constant, or
runtime-binary change occurred, so this interruption requires provenance
documentation rather than another plan amendment. Both interruptions fall in
block 6. All runs and all 30 blocks remain included; the two pauses are
additional possible within-block temporal confounds. M5 and M6 remain open.

## November 30: VM reboot and whole-study restart

This entry supersedes the running-evaluation status above. Recovery around
17:31 UTC observed a VM boot at **17:29:43 UTC**. Evaluation-002's
[campaign status](../results/m5-evaluation-002/campaign-status.json) retained
190 accepted records, but required evidence from run 190,
`b10-contended-frozen`, was zero bytes. Empty files include `integration.json`,
`manifest.csv`, `manifest.json`, `weights.csv`, `analysis.json`, source archive,
source diff/hash inventory, environment, state log, and process logs. Run 191,
`b10-contended-nice`, is partial. A previously accepted status cannot establish
current validity when its referenced files have lost their bytes. These
observations do not establish the reboot or corruption mechanism.

All remaining evaluation-001/002 artifacts are retained as interrupted,
incomplete engineering evidence. **The whole interrupted study is superseded
as the performance sample.** Its surviving prefix is not pooled with fresh
runs, and damaged runs are not selectively replaced. No held-out effect
estimates were inspected; this restart follows an integrity failure, not a
performance outcome. Earlier lifecycle-analysis and supervisor-interruption
records remain historical evidence for their recorded checks.

An initial preparation comparison for evaluation-003 preserved the 630 run
specifications, order, configuration, count, manifests, constants, binaries,
and helper identities. That preparation snapshot preceded the driver durability
amendment. The final frozen plan and confirmed launch are recorded in the next
entry; intermediate preparation hashes are not the final study identity.
This is a fresh entire study, not an extension of the accepted old prefix.

The real post-reboot `make smoke` passed in
[run-20261130T173257Z-ZiEcui](../results/smoke/run-20261130T173257Z-ZiEcui/run/verification.json).
Its [integration receipt](../results/smoke/run-20261130T173257Z-ZiEcui/integration.json)
has `passed: true`, `full_integration_verified: true`, and zero issues for the
Linux condition; cleanup passed with scheduler disabled. The
[console log](../results/study-003/post-reboot-smoke.log) preserves the actual
command and outputs. This closes the smoke script's earlier live-validation
gap; it does not establish post-reboot BPF behavior or a performance benefit.
At this initial recovery checkpoint, the terminal rehearsal and study launch
were still pending. Their subsequent results appear below. M5 and M6 remain
open pending the new evaluation, final analysis, report, actual Zoom
recording/access, and review gates.

## November 30: final evaluation-003 freeze and verified post-reboot checks

The [completed reboot audit](../results/reboot-audit-001/audit-summary.json)
found **188 intact status-listed runs**. Run 189 (`b09-quiet-equal`) lost derived
files while its raw data remained valid; run 190 (`b10-contended-frozen`) is
corrupt and run 191 (`b10-contended-nice`) incomplete. Its scope was integrity
and existing correctness gates only, without condition comparisons or effect
estimates. All prior study artifacts remain; no observations are reused.

Before the fresh study's first workload, `scripts/run_campaign.py` gained
between-run durability handling: flush the plan/manifests before launch, flush
raw evidence after each finite workload and analysis, then atomically publish
status before launching the next workload. Resume checks raw input and archived
helper hashes. Thirteen offline durability tests passed; the
[recorded Python suite](../results/post-reboot-backend-002/python-tests.log)
passed 113 tests overall. The new driver SHA-256 is
`5fca2693fbf9c4b8ad0b511e704af5a1afc47a3931cfb6b8dbee0ceb037bf808`.
The six other helpers, including the integration validator, and all four runtime
binaries remain unchanged. The measured-workload commands and implementation
are unchanged. Added inter-run I/O/spacing is explicit; guest `fsync` cannot
guarantee persistence if the host/storage stack does not honor it.

The final [evaluation-003 plan](../results/m5-evaluation-003/plan.json) SHA-256 is
**`7c903bd4f11d38f539d4752a6dbe3e373d6e3c4a1ccc0b79649c70549695a14e`**.
Its 630 specifications, randomized order, 30-block count, manifests, constants,
and four binaries match the interrupted study. Earlier preparation snapshots
are preserved in `preparation-history/`; they are not the final freeze.
[Launch](../results/study-004/launch.json) occurred at **17:42:10 UTC**, via the
detached `results/study-004/driver.py`, recorded PID **4562**. The
[execution log](../results/study-004/execution.log) preserves actual progress.
The fresh study is running; its performance results remain unverified.

Post-reboot [publication validation](../results/post-reboot-backend-001/publication/verification.json)
passed. The first post-reboot allocation series remains a failed receipt:
trial 2 recorded a **264.598 ms** publication gap and **15 expired kernel reads**
inside the settled interval. The [preserved diagnosis](../results/post-reboot-backend-001/steps-failure-diagnosis.json)
shows coherent expired publications correctly falling back to equal weight;
that still fails the unchanged live-weight gate. Concurrent pip/Matplotlib
installation with unrestricted affinity was reported and may have contributed,
but the saved evidence does not establish causation. Passing allocation-error
checks do not override the freshness failure. All three original trials remain.

After installation ended, the [complete clean repeat](../results/post-reboot-backend-002/steps/verification.json)
reran all three trials in a new directory with unchanged criteria. **3/3 passed**,
with worst settled CPU-share error **0.415108 percentage points**, disabled
scheduler and no remaining owned pins after cleanup. Earlier M2 numbers above
remain results for their original repetitions.

The [real terminal rehearsal](../results/demo/rehearsal-001/verification.json)
completed **1,500 requests**, passed
[full integration](../results/demo/rehearsal-001/integration.json) and cleanup,
and took **17.76 seconds**. Its [asciicast](../results/demo/rehearsal-001/recording.cast)
contains actual timestamped terminal output, with raw observations and process
receipts retained. **It is not a Zoom recording and establishes no performance
benefit.** M5 comparison/uncertainty analysis, final report review, a real
≤5-minute Zoom recording, instructor access, and submission remain open gates.

## November 30: M5 complete — fresh evaluation and analysis

Fresh [evaluation-003](../results/m5-evaluation-003/campaign-status.json)
completed **630/630 planned runs**. The
[analysis](../results/m5-evaluation-003/analysis/analysis.json) reports
`complete: true`, 630 usable runs, no issues/failures, and all **15** planned
contrasts: five comparisons in each of three regimes. Every contrast includes
all **30 paired blocks**. The [study driver](../results/study-004/verification.json)
passed at **21:28:25 UTC** after analysis, report figures, diagnostics, and the
predefined trace were generated. The final plan remains
`7c903bd4f11d38f539d4752a6dbe3e373d6e3c4a1ccc0b79649c70549695a14e`.

Every primary-area and paired-percentage **unadjusted 95% bootstrap interval
includes zero**. This study does not establish a benefit for cost adaptation,
live queue feedback, or the custom backend under its measured design. It does
not prove equivalence or absence of an effect. The intervals use 20,000
whole-paired-block resamples; requests and transitions are not independent
replicates. The 15 exploratory intervals have no familywise multiplicity
adjustment, and the capped sample-count heuristic did not guarantee precision.

| Comparison | Coverage | Primary and paired-percentage intervals |
|---|---|---|
| H1: cost minus calibrated static | Quiet, contended, queue building; 30 pairs each | All include zero |
| H2: full minus cost | Same three regimes; 30 pairs each | All include zero |
| H2: full minus calibrated frozen | Same three regimes; 30 pairs each | All include zero |
| Mechanism: equal bpos minus Linux | Same three regimes; 30 pairs each | All include zero |
| H3: full bpos minus full nice | Same three regimes; 30 pairs each | All include zero |

Exact estimates and intervals remain in
[paired-effects.csv](../results/m5-evaluation-003/analysis/paired-effects.csv)
and the [source analysis](../results/m5-evaluation-003/analysis/analysis.json).
The [report effect figure](../results/m5-evaluation-003/report-figures/paired-percentage-effects.pdf)
copies the mean within-block percentage changes and intervals from those
fields; it does not recompute them or use ratios of pooled means. Absolute
mean differences and mean within-block percentages are distinct estimands.
The [individual-run figure](../results/m5-evaluation-003/analysis/individual-run-area.pdf)
retains the dispersion of whole-run outcomes. VM interference, fixed phase
order, calibration size, discrete nice priorities, observation overhead, and
the new driver's between-run I/O remain interpretation limits.

The additional [latency CDF export](../results/m5-evaluation-003/latency-distributions/distributions.json)
includes all 630 runs, 30 per regime/mode condition, with no excluded requests.
[Curves](../results/m5-evaluation-003/latency-distributions/latency-cdfs.pdf)
average empirical CDFs across whole runs and show full observed support with
independent regime axes. They are descriptive and have no confidence bands;
they are not pooled-request percentiles or independent request-level tests.
The associated `latency-cdf-grid.csv` and `latency-runs.csv` retain the data.

[Diagnostics](../results/m5-evaluation-003/diagnostics/diagnostics.json) cover
all 630 runs and all 21 regime/mode groups, with complete metric groups and
**zero accepted nice lifecycle skips** in this fresh study. Run/group CSVs and
stage cohort-lag tables preserve explanatory measurements. The
[pipeline trace](../results/m5-evaluation-003/pipeline-trace/pipeline-trace.pdf)
uses the predefined first held-out block, full mode, queue-building regime;
its [metadata](../results/m5-evaluation-003/pipeline-trace/diagnostic.json)
records that selection rule. It is an illustrative saved-run diagnostic, not
a selected winning result or an independent effect estimate.

The separate [overhead analysis](../results/m5-overhead-001/analysis/analysis.json)
passed and preserves task CPU, BPF-runtime, diagnostic-on/off, and publication
latency tables. Its instrumentation perturbs execution; acquisition duration
does not measure all observer CPU work, and BPF invocation time does not
measure total scheduler overhead. No negligible-overhead claim follows merely
from a passing receipt. Its integration context is null; dedicated M4
integration evidence remains separately recorded.

No old evaluation-001/002 observation enters these results. Both interrupted
studies, the reboot audit, the nice lifecycle amendment, and the failed first
post-reboot allocation series remain preserved as engineering evidence.
The successful three-trial allocation repeat now has a
[reanalysis receipt](../results/post-reboot-backend-002/steps/reanalysis.json)
and [visually inspected CPU-share plot](../results/post-reboot-backend-002/steps/cpu-share.png);
all three trials pass without replacing the earlier freshness failure.
The recorded final [Python check](../results/study-004/final-python-tests.log)
ran 125 tests: 124 passed and one rendered-figure test was skipped in that suite.
The [separate rendered-figure test](../results/study-004/final-cdf-render-test.log)
then passed. These checks are separate from the live gates.

M5 execution and analysis are complete. At analysis completion the report was
still being finalized; its subsequent build and review appear below. The real
terminal rehearsal remains verified, but its cast is not Zoom.
The [read-only GitHub access check](../results/m6-access-check-001/verification.json)
returned 404 through the connector. It did not establish private-repository
or instructor access and does not prove the repository is absent. No sharing
changes occurred. M6 remains open for final report/local-package review, a real
accessible ≤5-minute Zoom recording, instructor access, user review, and
submission; no push or publication is implied by these local artifacts.

## November 30: final report and local delivery status

The [final report PDF](../output/final-report/build-final-002/main.pdf) passed
the [build receipt](../output/final-report/build-final-002/verification.json)
at 21:38:28 UTC: five US Letter pages, including references, with all five
rendered previews retained. PDF SHA-256 is
`6474722988d8ea6b58f0f38392448532616b3ce37619ba8b342131428e80a98a`.
The report includes the paired-effect figure, descriptive latency CDFs,
selected secondary summaries, and CPU/service and cohort-lag diagnostics.

The subsequent [agent visual review](../output/final-report/build-final-002/visual-review.json)
passed for exactly this PDF and all five pages. An
[independent content/layout review](../results/study-004/report-independent-review.json)
passed at 21:41:16 UTC with no material issues; it checked reported findings
against saved evidence and inspected all pages. The build receipt's original
`visual_review_pending` flag predates these reviews. Neither review substitutes
for student technical review or verifies every external citation independently.

The planned local package is `output/final-delivery-001`. Packaging is not yet
verified at this documentation freeze; its generated `DELIVERY_STATUS.json`
will be authoritative. Source/raw archives, report source/PDF/previews and
hash inventories are local deliverables, with historical failed attempts
preserved. The verified live terminal rehearsal remains an actual asciicast,
not a Zoom recording. M6 stays open for a real accessible ≤5-minute Zoom
recording, verified instructor access, user review and submission. The
read-only GitHub 404 check leaves access unverified; no publication, sharing
change or submission has occurred.
