# M3 workload and observation pilot — November 30, 2026

All three prespecified diagnostic regimes passed the [suite receipt](verification.json).
These are dry-controller Linux runs on the ARM64 VM, with no live BPF or nice
actuation. They identify useful workload regimes; they do not establish a
scheduling-policy performance benefit.

The [protocol](protocol.json) was saved before execution. Each request has
3,600,000 fixed operations: a 400,000-operation unit multiplied by rotating
cohorts `(2,3,4)`, `(4,2,3)`, and `(3,4,2)`. Three five-second arrival phases
use a common operation budget, bounded queues of capacity eight, workers on
guest CPU 1, and generator/controller on CPU 0. Every manifest is hashed and
every request drained. Observation and control cadence are 20 ms; the
observation TTL is 250 ms. Binaries remained unchanged throughout the suite.

| Regime | Offered requests/s | Requests completed | Observation frames | Frames with at least two OS-R workers | Frames with a full queue | Frames with output blocking |
|---|---:|---:|---:|---:|---:|---:|
| Quiet | 40 | 600 | 748 | 174 (23.3%) | 0 | 0 |
| Contended | 105 | 1,575 | 756 | 468 (61.9%) | 0 | 0 |
| Queue building | 160 | 2,400 | 926 | 795 (85.9%) | 884 (95.5%) | 367 |

The quiet control is lower load and queue-free, with some observed runnable
competition. The contended case increases runnable competition without filling
the bounded queues. The queue-building case sustains full queues and healthy
output-blocked observations.

| Regime | Worker CPU increment A / B / C (s) | Runnable-delay increment A / B / C (s) |
|---|---|---|
| Quiet | 1.957 / 1.904 / 1.894 | 2.938 / 2.182 / 2.018 |
| Contended | 4.080 / 4.039 / 4.052 | 7.086 / 5.959 / 5.707 |
| Queue building | 6.125 / 6.122 / 6.113 | 9.026 / 10.022 / 9.289 |

Actual `/proc/TID/schedstat` runnable-delay increments were available while
`kernel.sched_schedstats=0`; no sysctl was changed. Queue-building sampled
full-queue dwell was 17.692 / 9.047 / 6.009 s for ingress / B / C over an
18.886 s observation span. Dwell holds each sampled state until the next frame;
it is an estimate, not an exact scheduler-event duration. Frame counts include
startup and final drain, and finite VM measurements do not imply host isolation.

Producer/controller snapshot joins compared 775 / 776 / 945 controller rows
against their exact producer `(run_id, observed_mono_ns)` frames with zero
queue, held-job, or cost-age mismatches. Repeated reads of a frame are valid.
The producer does not log the snapshot's completed counter, so this join does
not claim to verify that field. The independent completion journal verifies
request coverage and drain.

Raw observations, arrivals, completions, per-stage journals, commands, exits,
analysis and snapshot-coherence reports live under [quiet](quiet/),
[contended](contended/), and [queue_building](queue_building/). The saved
`source.tar.gz`, `source.diff`, source/binary hashes, environment and process-name
snapshot identify this implementation and execution. All three cases exited
cleanly and removed their owned telemetry. These rates are available for the
subsequent calibration and held-out design; no pilot outcome here selects a
winning scheduling condition.
