# Pipeline observation protocol and measurement limits

This document describes the current **telemetry ABI 3 implementation**, reviewed
November 30, 2026. It is a protocol description, not a claim that every live
M3–M5 completion gate has passed. Use [VALIDATION.md](VALIDATION.md) and each
run's raw receipts for verified results and the exact sources exercised.
The BPF weight-map ABI and its independent publication protocol are described
in [WEIGHT_PUBLICATION.md](WEIGHT_PUBLICATION.md).

## Data ownership and ABI

The authoritative structures are `Snapshot` and `SharedTelemetry` in
[`bpos-ipc`](../crates/bpos-ipc/src/lib.rs). A benchmark creates a new file with
`create_new`, mode `0600`, sizes it to the native `repr(C)` shared layout, and
maps it with `MAP_SHARED`. New pages are zero-filled. The producer sets version
3 and the magic value atomically; it never clears an already visible mapping
with non-atomic writes. An opener checks exact file size, magic, and ABI version.
An incompatible or incompletely initialized file is rejected and may be retried
on a later controller tick. Files are not a cross-architecture interchange format.

| Fields | Meaning |
|---|---|
| `capacity`, `queued[3]`, `held[3]` | Bounded queue capacity, queued requests, and whether each worker holds a request. |
| `count[3]`, `compute_cpu_ns[3]`, `last_sample_ns[3]` | Completed computation samples, accumulated computation CPU time, and the monotonic time of the latest such sample. |
| `offered`, `completed`, `done` | Producer admission attempts, recorded final-stage completions, and successful joined-worker completion. |
| `run_id`, `source_pid`, `source_start_ticks` | Run generation and source process identity. |
| `observed_mono_ns`, `healthy` | Start time of the observation pass and whether that pass met its validity checks. |
| `worker_tids[3]`, `worker_start_ticks[3]` | Stage worker identity, including kernel process-start ticks. |
| `worker_state[3]`, `os_state[3]` | Application state and sampled operating-system thread state. |
| `worker_cpu_ns[3]`, `runnable_delay_ns[3]` | Kernel-accounted cumulative worker CPU execution and runnable waiting time. |
| `stage_phase[3]` | Cohort currently held by each stage; this is distinct from the generator's arrival-phase transition. |
| `terminal_ack` | Independent consumer acknowledgement of a terminal `run_id`; excluded from `Snapshot` and the producer sequence transaction. |

Every shared field accessed concurrently is an aligned atomic integer.
Booleans use atomic `u32` values in shared storage. Only the producer writes the
snapshot payload; the controller writes only `terminal_ack`. The supported
implementation assumes the same Linux host/ABI and process-shared hardware
atomics, as used on this ARM64 guest. External non-atomic writers, truncation of
a live mapping, or arbitrary third-party mutation violate the contract.

## Coherence argument

The benchmark's one pipeline mutex protects queues, held flags, application
state transitions, and computation counters. Workers change these under that
mutex. The observer uses `try_lock` to copy the worker identities. A busy
mutex at this point skips the pass. The initial main-thread
publication completes before the observer starts. Subsequent snapshot
publications have one writer and take place while the observer holds the mutex.

The shared-memory transaction uses **sequentially consistent operations for
both sequence and payload**, rather than depending on an acquire read alone:

1. The writer increments the 64-bit sequence to odd, stores every payload
   field, and increments the sequence to even.
2. A reader loads the sequence, rejects an odd value, loads every payload
   field, and loads the sequence again.
3. It accepts only if both surrounding values are the same even value. After
   500 unsuccessful attempts, `snapshot()` returns `WouldBlock`.

All these operations participate in the sequentially consistent total order.
With a single writer and no sequence wrap, equal even surrounding reads exclude
an intervening writer transaction. The accepted payload therefore belongs to
one completed publication. The atomics also avoid mixed atomic/non-atomic Rust
access. The separate acknowledgement field does not break the single-writer
snapshot rule because it is never included in the sequence-protected payload.

This is a conservative synchronization argument, with explicit assumptions; a
stress test is supporting evidence rather than a proof of every interleaving.
The existing IPC concurrency/replacement unit test uses two mappings and
concurrent threads. It is not by itself a separate-process ARM64 stress result.
Real producer/controller traces provide additional checks described below.

The observer normally releases the mutex for sequential `/proc` reads and
reacquires it to merge the results with the current queue and computation
counters. A changed worker identity discards the pass. If a worker finished
during the reads, its final accounting wins. OS state and application state
can describe different instants within the recorded acquisition interval.

## Observation freshness, computation age, and worker states

The observer runs on the configured control CPU, normally every 20 ms. Before
trying the state mutex it records the observation start time. For every
unfinished worker it reads `/proc/<source>/task/<tid>/stat` and `schedstat`,
checks the recorded start identity, and samples OS state and scheduler
accounting. It accepts `R`, `S`, and `D` as observable live states. A stopped,
zombie, missing, or identity-mismatched worker makes that pass unhealthy.

After the reads, it measures elapsed observation duration. A pass lasting more
than the configured observer interval is unhealthy. `observed_mono_ns` records
the **start**, not the end, so time spent reading or being descheduled cannot
make older evidence appear freshly observed. `observation_duration_ns` is
preserved in the producer CSV; it is not a shared ABI field. Publication and
CSV I/O after that measurement can add delay, which remains visible in
observation age. For each published pass, `observer_lock_hold_ns` sums the
monotonic intervals from just after acquiring the mutex until just before
releasing it, including the final publication. It excludes time waiting to
acquire the mutex. All three stage rows repeat the same frame value.
The experimental control option `--observer-read-under-lock` holds the mutex
through the OS reads, as the December evaluation did before this counter existed.
At 105 requests/s, moving those reads outside the mutex cut mean lock time by
98.4% for both tested policies. The effect on the full policy’s request
completion score remained uncertain. [Matched observer experiment](../results/observer-lock-20261211-NjdYWwrd/summary.md)

| `worker_state` | Application interpretation |
|---:|---|
| 0 | Startup; identity not yet established. |
| 1 | Input-wait path, including brief transitions before taking the next job. |
| 2 | Holds a job in the computation path. |
| 3 | Downstream push path; it may wait for queue space. |
| 4 | Worker computation loop finished and final accounting captured. |
| 5 | Final-stage completion-log I/O path. |

Application states name code paths, not authoritative runnable status. A held
job can be computing, blocked on downstream capacity, or waiting for I/O.
`R` indicates runnable or running when sampled; `S` and `D` are not runnable
competition evidence. Healthy `D` means the thread was successfully observed,
not that its I/O is progressing. The observer uses a synthetic `X` state for
finished workers and skips subsequent `/proc` reads for them; those rows do
not attest that the thread still exists. Worker shutdown includes file sync
after the final accounting capture; those last operations are not included in
that worker's final recorded CPU counter.

Producer CSV diagnostics additionally record `runtime_policy`, `actual_cpu`,
and `start_ticks`. Policy and processor come from `/proc` stat. The processor
field is the CPU on which the thread last executed, not proof that it is
currently executing. At finished-state rows these diagnostics can be the last
sampled values. Check live states when validating affinity and SCHED_EXT policy
7; do not treat terminal rows as fresh enrollment evidence.

The controller has a separate observation TTL, default 250 ms. It rejects zero,
future, expired, or explicitly unhealthy observations before using policy
feedback. Equality at exactly the TTL is accepted; strictly older data is
expired. It also independently checks process/worker identity and rechecks age
at actuation. The controller logs the age used for the decision and applies
equal weights if the observation expired during the tick. The nominal cadence
does not guarantee a hard response deadline under OS descheduling or a stalled
backend syscall.

Controller CSV rows record `tick_start_ns` before acquiring telemetry.
`time_ns` is the clock used for the logged observation age. The controller
checks trusted snapshots at backend entry. The BPF backend checks again at
`map_publish_begin_ns` and uses that clock for the decision it records. Earlier
BPF traces and the dry and nice backends use the backend-entry check. Subtract
`tick_start_ns` from `update_begin_ns` to measure the time before actuation.
An observation acquired during a tick can have a timestamp later than tick
start. For earlier CSVs the diagnostic exporter uses the original recorded
tick timestamp when distinguishable and leaves ambiguous tick timings empty.

`last_sample_ns` has a different meaning: a stage may legitimately produce no
new computation sample while idle or blocked. Once startup qualification is
complete, fresh healthy observations allow the cost estimate to remain valid
without a new sample. An old computation sample alone does not expire the
observation. Conversely, the fault option `--observer-freeze-after-ms` leaves
the observer timer alive while suppressing new observations; the controller
must then fall back even while it continues publishing current-time weight
tuples. The BPF publication TTL is an additional, independent defense against
a publisher that stops updating. A BPF controller cadence longer than 250 ms
also creates intervals of equal-weight fallback between successful updates.

## Identity, replacement, and restart behavior

The source identifies itself with `(run_id, source_pid, source_start_ticks)`.
The run ID is derived from monotonic time at creation. `/proc` start ticks and
the PID/TID together distinguish ordinary numeric ID reuse. These are lifetime
checks for owned experiments, not authentication against malicious writers.
For each active worker the controller checks both membership under the source
process's `/proc/<pid>/task` directory and the recorded start identity. Stopped,
dead, missing, or reused identities are rejected.

`TelemetryMap::is_current` compares device and inode of the open file with the
current pathname. The controller checks before reading and again after the
snapshot; replacing a path does not make an old mapped inode current. On a
detected change it drops the old mapping and opens the new generation on a
subsequent iteration. This is not an atomic filesystem transaction against an
adversarial replacement after the final check. Generation/lifetime checks and
the bounded TTL provide additional validity checks.

The controller resets cost/weight tracking when the source identity changes,
when cumulative computation count or CPU time regresses, or when observation
time regresses. It establishes fresh counter baselines and emits equal output
for the reset tick. Cost, frozen and full modes learn each stage's service
cost as its samples arrive. Output stays equal until every stage has supplied
a post-baseline delta averaging 100 ns through 60 s of computation per
completion, inclusive. Static and equal modes qualify once every stage has
a new completion. Qualified static output uses the configured vector.

The weight smoother starts from the last applied equal decision and its
timestamp at startup and after a fault. A transient unhealthy observation
preserves the stage cost estimates and their sampling clocks. When the same
generation recovers, the next valid counter delta updates those estimates
and the elapsed control interval determines how far the weights move.

## Terminal acknowledgement and cleanup

Successful completion uses an explicit handshake so an early unlink cannot
hide the terminal observation from a controller:

1. The benchmark joins all workers and sets `done` only if no worker/generator
   error was recorded. The observer continues publishing fresh terminal
   observations while the main thread waits for acknowledgement.
2. A controller accepts `done` only through the normal freshness, health, and
   source-identity checks. It records a terminal row and requests equal output.
   If a slow controller tick sees an expired terminal observation, it retries
   at short intervals while the producer is still publishing terminal samples.
3. It calls backend `finish`: withdraw BPF publication, or restore tracked live
   nice workers to zero; the dry backend has no scheduling controls to reset.
   It flushes the controller CSV and only then stores the terminal `run_id` in
   the independent atomic acknowledgement field.
4. The producer accepts an acknowledgement only for its nonzero run ID. It
   stops and joins the observer, finishes its final CSV, and its ownership guard
   removes the telemetry pathname only if device/inode still identify its file.

`--require-controller` turns a missing acknowledgement into a benchmark error.
The wait covers one configured observer interval, the longest supported
controller interval (10 seconds), and one second of grace.
`scripts/run_pipeline.py` supplies this flag. Standalone runs wait up to one
second and can exit without a consumer. An acknowledgement certifies successful
backend-finish calls and a userspace CSV
flush; it is not a disk/power-loss durability guarantee. It also does not assert
that the benchmark's later final-CSV operation succeeded. Final process exits
and runner receipts are still required.

On ordinary errors, the benchmark's ownership guard attempts to unlink only
its own telemetry inode. SIGKILL and default fatal signals cannot run Rust
destructors. The finite runner therefore owns the child lifetimes and records
its own teardown, scheduler state, pins, and remaining mapping. Preserved
arrivals remain the complete intended schedule, even when admission was blocked
or execution aborted. The generator's live `offered` count can lag that schedule
and must not define the primary unfinished-request metric.

The generator sets the replay origin after the observer and all workers are
ready. Before admitting a request it syncs the absolute arrivals journal. If
the journal misses the first scheduled arrival, the run exits with an error
and retains the journal. Choose a `--delay-ms` that allows time for that sync.

Each final-stage completion timestamp is taken at the end of its computation,
before completion-log I/O. A successful log append increments `completed`.
Computation count at stage C can temporarily be ahead of that completion count;
they must not be substituted for one another. Completion appends and sync on
normal exit preserve useful raw evidence, but an interrupted write can leave
a partial final row. Preserve such files and classify them as invalid or
incomplete; never manufacture a missing completion.

## Kernel accounting and dispatch diagnostics

The implementation was checked against local Ubuntu source
`/home/vboxuser/linux-7.0.0-43.43`, not inferred from the sysctl name:

| Source | Relevant behavior |
|---|---|
| `fs/proc/base.c`, `proc_pid_schedstat` | Exposes `task->se.sum_exec_runtime`, `task->sched_info.run_delay`, and dispatch count when `sched_info_on()` is true. |
| `include/linux/sched/stat.h`, `sched_info_on` | Tests compiled `CONFIG_SCHED_INFO`; it does not read `kernel.sched_schedstats`. |
| `kernel/sched/core.c`, `enqueue_task`, `dequeue_task`, `prepare_task_switch` | Calls generic scheduling-info enqueue/dequeue/switch hooks. |
| `kernel/sched/stats.h`, `sched_info_arrive`, `sched_info_dequeue`, `sched_info_switch` | Accumulates runnable delay when queued time is accounted; switch accounting covers non-idle tasks without a fair/SCX filter. |
| `kernel/sched/ext.c`, `update_curr_scx` | Calls common execution-runtime accounting. |

This guest has `CONFIG_SCHED_INFO=y`. Consequently a recorded
`kernel.sched_schedstats=0` does **not** establish that per-thread runnable delay
is unavailable, and that sysctl need not be changed for these fields. Positive
increments under actual contention still need live evidence for each experiment.
These counters update at scheduling/accounting events and `/proc` reads are
not a simultaneous locked snapshot. Short-interval deltas can lag execution
or pending wait time; a zero delta does not prove absence of competition.
Both live and final worker CPU counters use the same `schedstat` source.
Computation-only cost samples separately use `CLOCK_THREAD_CPUTIME_ID` around
the CPU loop; the two metrics measure different scopes.

With loader diagnostics enabled, `kernel.csv` records the whole publication
consumed by the BPF running callback, effective fallback reason/weight, actual
run interval, slices, runnable flag, and custom-enqueue marker. Controller
readback confirms publication; it does not alone confirm kernel consumption.

Successful BPF rows record `map_publish_begin_ns` and `map_publish_end_ns`
around the map write. Userspace readback follows the write and finishes before
`update_end_ns`. The overhead export bounds the delay from map visibility to
the earliest captured read of each epoch. The lower bound is the earliest
kernel read start minus the write end, clipped at zero. The upper bound is
the earliest kernel read end minus the write start. CSVs predating the write
timestamps use the enclosing backend interval. Each export row records which
interval supplied the bounds. Unobserved epochs have no latency estimate.

For lossless event analysis require zero dropped events/storage failures and
reconcile records with stopping counters. A missing custom-enqueue marker is
not proof of a particular idle path, and an assigned slice is not actual run
duration. Counters, `/proc` observation, ring events, and shared-state locking
all have overhead. Compare instrumentation settings consistently and measure
the impact before interpreting policy performance, particularly in this VM.

## Evidence checks and remaining claims

A useful separate-process consistency check joins each controller row by
`(run_id, observed_mono_ns)` to producer observation rows grouped by
`(run_id, time_ns)`. A complete producer group has exactly stages 0, 1, and 2
with common health, terminal state, and duration. Queue and held vectors must
match exactly. For each stage, controller sample age must agree with its row
time minus the producer's `last_sample_ns`, allowing only CSV rounding; absent
or future samples explain `NaN`. Repeated controller reads of one observation
are valid. The initial observation-time-zero publication is a distinct,
explicitly uninitialized case. Missing or partial producer groups cannot be
silently accepted as coherent evidence in a successful run.

This comparison is implemented as `snapshot_coherence` in
[`scripts/validate_pipeline.py`](../scripts/validate_pipeline.py); inspect the
per-source snapshot-coherence receipt to see whether a particular run passed.
Aborted-source coverage failures are retained separately and do not become a
drained workload result. The comparison covers only
fields preserved on both sides and cannot replace the ordering argument or
prove unlogged fields consistent. In particular, the present producer CSV does
not log `completed`; do not reconstruct that field from stage-C computation
count. The benchmark publishes before appending its observation rows, so an
aborted process may leave a controller-read observation without all CSV rows.
That is an evidence-coverage failure, not automatically proof of memory tearing.

M3 also requires startup, healthy idle, blocked work, frozen observations,
stopped/dead source, source replacement, controller restart, terminal handling,
and abort preservation checks. M4 additionally requires real backend readback,
worker identity/affinity/enrollment, all comparison conditions, calibration
freeze, and requested-to-consumed-to-service linkage. A request trace that drains
successfully is useful functional evidence, but does not by itself satisfy
these observation, integration, contention, or performance gates.
