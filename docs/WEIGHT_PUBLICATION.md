# Coherent weight publication and allocation validation

Implemented and first verified November 30, 2026 on the ARM64 Ubuntu VM.
This protocol supersedes the original unsynchronized 24-byte array value.
It establishes publication coherence, not telemetry freshness or pipeline benefit.

## Protocol and synchronization argument

`stage_weights` remains a one-entry ordinary BPF array. Its 32-byte value is:

| Offset | Field | Bytes |
|---|---|---|
| 0 | BTF `struct bpf_spin_lock` | 4 |
| 4 | `present` | 4 |
| 8 | epoch | 4 |
| 12 | three stage weights | 12 |
| 24 | `updated_mono_ns` | 8 |

The loader initializes the slot as absent before attachment. Every live writer
uses `BPF_MAP_UPDATE_ELEM` with `BPF_F_LOCK` (4); inspection uses the same flag
with `BPF_MAP_LOOKUP_ELEM`. `WeightPublisher` is the shared Rust implementation
used by the controller and validation harness. It checks the map type, key
size, value size, and capacity, rejecting old map layouts before writing.

At the start of a run and on each in-place slice renewal, BPF acquires that slot's `bpf_spin_lock`, copies
`present` and the complete vector to local storage, and releases the lock.
There are no helper calls inside the critical section. It then checks the
copied tuple and saves its effective weight for the next accounting interval.
The stage index is read once and bounds-checked before use.

The matching kernel's `array_map_update_elem()` calls
`copy_map_value_locked(..., false)` for `BPF_F_LOCK`. That function disables
preemption, takes the destination value's spin lock with IRQ save, copies the
value fields (excluding the lock), then releases the lock and restores IRQs
and preemption. Lookup with this flag takes the source value's same lock.
The BPF lock helpers use the corresponding kernel lock operations. Mutual
exclusion and their acquire/release ordering therefore cover all payload
fields, including on ARM64. A reader obtains either the complete preceding
publication or the complete succeeding one. The array slot cannot be deleted
or recycled. Epochs identify publications; their monotonicity is not the
synchronization mechanism. The proof assumes all participating writers obey
the locked-update protocol; a privileged raw unlocked write violates it.

Audited local sources in `/home/vboxuser/linux-7.0.0-43.43`:
`kernel/bpf/arraymap.c` (`array_map_update_elem`), `kernel/bpf/helpers.c`
(`copy_map_value_locked`, spin-lock helpers), `kernel/bpf/syscall.c`
(locked lookup), and `kernel/bpf/verifier.c` (map/program lock compatibility).
The C ABI has compile-time size checks; Rust tests check sizes, offsets, and
decoding. BPF build, verifier acceptance, attachment, and concurrent live
execution were verified against this kernel and libbpf-rs 0.27.2.

## Defined fallback behavior

| Reason | Meaning | Effective weight |
|---|---|---|
| 0 | Present, valid vector and publication time | Selected stage weight |
| 1 | Missing TID registration | 1000 |
| 2 | Stage index outside 0–2 | 1000 |
| 3 | Publication absent (`present=0`) | 1000 |
| 4 | Timestamp zero | 1000 |
| 5 | Timestamp in the future | 1000 |
| 6 | Publication age strictly greater than 250 ms | 1000 |
| 7 | Any weight outside 150–2700, or sum not 3000 | 1000 |

Invalidity now rejects the entire vector, rather than just one selected weight.
Absence is explicit: `withdraw()` clears `present` under the lock; permanent
array slot zero cannot be deleted. Missing TID entries are tested separately
by deleting registrations while the workers continue to run. A null weight-map
lookup has a defensive fallback but is unreachable for this valid array schema;
that branch is not claimed as separately fault-injected.

Expiry is checked whenever the scheduler starts or renews a worker's grant.
Each grant uses the weight read at its start. An uninterrupted CPU-bound worker
can therefore consume a new publication or discover expiry at its next renewal.
The controller checks observation freshness separately.

## Diagnostics and lifetime

The loader's optional `--events FILE` records one row per accounting interval.
`renewed=1` marks an interval ending in an in-place renewal and `renewed=0`
marks a stopping callback. Each row includes the publication, read and interval
timestamps, effective weight and reason, task and CPU identity, slice endpoints
and runnable flag. The custom enqueue flag describes how the physical run began
and carries through its renewals.

The scheduler snapshots Linux's per-task `se.sum_exec_runtime` counter at
the start and end of each interval. Virtual time increases by the integer part of
`(exec_stop_ns - exec_start_ns) * 1000 / effective_weight`. Linux updates
this execution counter before calling stopping, including when a worker
blocks with time left on its slice. Diagnostics record both counter readings
and the task's virtual time immediately before and after the charge. The
analyzers replay each update, including unsigned 64-bit virtual-time wrap.
The previous interval's ending counter is also the next renewal's starting
counter. On a blocking dequeue, Linux can add a final CPU increment after its
stopping callback. On that worker's next run, BP-OS adds this increment to its
wakeup virtual time using the previous weight. Diagnostics record the extra CPU
as `resume_cpu_ns` and the base virtual time as `resume_vtime_before`. Task
enrollment resets this carry. Accounting coverage ends at the last recorded stop.

When Linux asks for the next worker, the running worker is still outside the
shared dispatch queue. BP-OS projects its virtual time with the CPU it has used
in the current interval. When the queue is empty or the projection is earlier
than the first waiter's virtual time, BP-OS charges that interval and gives
the current worker another 1 ms grant on CPU. Otherwise a queued worker runs
and the stopping callback charges the outgoing interval. Direct dispatch to an
idle CPU and the last-worker local fallback also use grants of at most 1 ms.

Dropped events and task-storage allocation failures are counted. Verification
requires both counters to be zero. The number of rows of each kind must match
the corresponding stopping and renewal counters. Snapshot collection and
callback counters are active with the ring disabled.

The loader refuses existing schedulers and project pins. An ownership guard
removes only pins this instance successfully created, after its struct_ops link
is dropped, including on ordinary errors. SIGINT and SIGTERM cause normal
shutdown. Finite runners stop children on exceptions and timeouts, preserve
failure receipts, and check disabled state and absent pins. SIGKILL cannot run
destructors; a forced kill with leftover pins is a failed cleanup, never a pass.

## Reproduce M1 and M2

Use unique output directories; the runners refuse to overwrite evidence.

```bash
cargo test --workspace
cargo build --release --workspace
LINUX_TREE=/home/vboxuser/linux make bpf
make loader
sudo python3 scripts/weight_step.py --suite publication --output results/m1/NEW-RUN
sudo python3 scripts/weight_step.py --suite steps --output results/weight-step/NEW-RUN
sudo python3 scripts/weight_step.py --suite competition --output results/competition/NEW-RUN
sudo python3 scripts/weight_step.py --suite solo --output results/solo/NEW-RUN
python3 scripts/analyze_weight_step.py results/weight-step/NEW-RUN
python3 scripts/analyze_weight_step.py results/competition/NEW-RUN
python3 -m unittest discover -s scripts -p 'test_weight_analysis.py'
```

The runner pins three independent workers to CPU 1, and the
publisher, monitor, and loader to CPU 0. Other distinct available CPUs can be
specified explicitly. Only workers enroll in SCHED_EXT. CPU time is measured
using POSIX per-thread CPU clocks obtained with `pthread_getcpuclockid`, sampled
from the control thread every approximately 20 ms. Active workers continuously
compute. The competition suite parks C for its two-worker phases. The analyzer
checks each worker's expected state, CPU and policy 7.

M1 alternates distinct valid tuples at a requested 100 µs cadence, then injects
absent, invalid, zero/future/stale timestamp, missing-registration, and invalid
stage inputs. Actual publication rates and syscall intervals are recorded.
Each consumed tuple is compared to its exact published epoch, weights, timestamp,
and presence flag. Read/write interval overlap is allowed at the atomic update
boundary. Each vector must be observed at least 20 times for every stage, with
at least 1000 stress publications. Stress is supporting evidence, not a proof
for every possible interleaving.

M2 uses three independent loader/probe lifetimes, each with four five-second
phases: equal → favor A → favor B → equal, followed by a 1.5-second expiry check.
The favored vectors are `[1500,750,750]` and `[750,1500,750]`. Settings are saved
in `protocol.json` before attachment. For each five-second phase, analysis
excludes the first second and computes service over `[start+1s,start+5s]`, using
linear interpolation between CPU-clock samples. Each worker needs samples inside
the settled window, with both endpoints bracketed within 40 ms (two nominal
sample periods). Gaps between interior samples may span at most one 250 ms
reporting bin. Shares are normalized by total
worker CPU time. Every stage must fall within five percentage points of its
normalized weight; aggregate service must consume at least 80% of the guest CPU.
All settled state samples must be runnable/enrolled, with no blocked kernel run.
The expiry phase uses a 100 ms initial exclusion for its reason checks and one
unequal publication; every read after its 250 ms deadline must use equal weights.

The competition suite also runs three independent trials. With C asleep,
it requests 80/20 and then 20/80 of the active workers' CPU. After waking C,
it requests 70/15/15 and then 15/70/15. It applies the same four-second
measurement windows, CPU-clock checks, utilization threshold and five-point
share tolerance. It verifies that only the expected workers appear in the
kernel trace during each window. Current diagnostic suites also require
both recorded slice endpoints to be at or below 1 ms.

The solo suite parks B and C while A receives two different live weights and
then one publication that expires. At least 95% of A's exhausted intervals in
each settled solo window must end in an in-place renewal. The trace must show
a renewal carrying A from a valid weight to the equal fallback. The suite
then wakes B and measures a 20/80 CPU split with C still asleep.

Every run saves source revision, dirty diff, a source archive and hashes,
executable hashes, environment, exact commands, raw publications/readbacks,
per-thread CPU samples, kernel events, attachment samples, and cleanup receipts.
Failures and earlier successful runs remain in place.

The analysis uses only Python's standard library. Plotting additionally uses
matplotlib; the exact plotting environment is saved with the figure:

```bash
python3 -m venv /tmp/bpos-plot
/tmp/bpos-plot/bin/pip install -r results/weight-step/run-001/plot-requirements.txt
/tmp/bpos-plot/bin/python scripts/analyze_weight_step.py results/weight-step/run-001 \
  --plot /tmp/cpu-allocation.png
```

On this guest, venv initially lacked pip; the development plotting environment
was bootstrapped under `/tmp/bpos-analysis-venv` using PyPA's HTTPS get-pip script.
No system Python or kernel/toolchain packages were replaced.

See [the dated validation record](VALIDATION.md) for verified results and
[the handoff](AGENT_HANDOFF.md#9-milestones-derived-from-the-submitted-report)
for M3–M6 completion gates. H1–H3, end-to-end adaptive policy benefit, telemetry
freshness, calibrated controls, and the nice adapter remain unverified.
