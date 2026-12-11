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

In `bpos_running`, the BPF reader acquires that slot's `bpf_spin_lock`, copies
`present` and the complete vector to local storage, and releases the lock.
There are no helper calls inside the critical section. It then checks the
copied tuple and saves its effective weight for `bpos_stopping` to charge.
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

Expiry is checked when a running callback reads the tuple. A currently executing
run keeps the weight saved at its start. No callback means no timer-driven
weight change. A fresh publication can still carry stale observations: solving
that is M3, and this change does not mark the existing telemetry protocol healthy.

## Diagnostics and lifetime

The loader's optional `--events FILE` enables a ring buffer containing one row
per stopping callback. Each row includes the whole tuple consumed at running,
read start/end times, effective weight/reason, TID/stage/CPU, actual run interval,
assigned and remaining slice, runnable flag, and whether custom enqueue preceded
this execution. A zero marker means no custom enqueue preceded that run; it
does not by itself prove a particular kernel idle path. Dispatch/move counters
and the kernel path marker provide complementary evidence.

Dropped events and task-storage allocation failures are counted. Verification
requires both counters to be zero and the event count to equal stopping
callbacks. Ring emission is optional; snapshot, path tracking, and counters
still have overhead. These runs do not quantify that overhead.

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
python3 scripts/analyze_weight_step.py results/weight-step/NEW-RUN
python3 -m unittest discover -s scripts -p 'test_weight_analysis.py'
```

The runner pins three independent, continuously busy workers to CPU 1, and the
publisher, monitor, and loader to CPU 0. Other distinct available CPUs can be
specified explicitly. Only workers enroll in SCHED_EXT. CPU time is measured
using POSIX per-thread CPU clocks obtained with `pthread_getcpuclockid`, sampled
from the control thread every approximately 20 ms. Workers perform no sleeping,
blocking, logging, or sampling inside the measured compute loop. `/proc` samples
verify `R` state, CPU, and policy 7; kernel stopping events check runnable state.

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
