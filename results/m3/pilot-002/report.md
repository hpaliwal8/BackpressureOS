# M3 pilot revalidation after terminal-accounting fix — November 30, 2026

All three regimes passed the [suite receipt](verification.json), including
producer/controller snapshot coherence and exact cumulative-counter
monotonicity. This repeats [pilot-001](../pilot-001/report.md) after a real
terminal-accounting race was corrected. The prior raw evidence remains intact.
These are dry-controller Linux runs; they establish diagnostic workload
regimes and observation behavior, not an adaptive-scheduling performance benefit.

The [protocol](protocol.json) retained the same parameters: 400,000 operations
per nominal millisecond, fixed total work of 3,600,000 operations per request,
rotating `(2,3,4)`, `(4,2,3)`, `(3,4,2)` cohorts, three five-second phases,
capacity-eight queues, workers on guest CPU 1, and generator/controller on
CPU 0. Observation and control cadence remain nominally 20 ms, with a 250 ms
observation TTL. All scheduled requests drained; benchmark/controller hashes
were unchanged during the suite, and all owned resources were cleaned up.

| Regime | Offered requests/s | Requests completed | Observation frames | Frames with at least two OS-R workers | Frames with a full queue | Frames with output blocking |
|---|---:|---:|---:|---:|---:|---:|
| Quiet | 40 | 600 | 747 | 178 (23.8%) | 0 | 0 |
| Contended | 105 | 1,575 | 752 | 466 (62.0%) | 19 (2.5%) | 0 |
| Queue building | 160 | 2,400 | 921 | 786 (85.3%) | 882 (95.8%) | 361 |

The quiet regime remains queue-free, with some runnable competition. The
contended regime has occasional full ingress queues in this repeat, unlike
the first pilot; it must not be described as entirely queue-free. Its sampled
full-ingress dwell is 0.402 s over a 15.515 s observation span. The queue-building
regime has sustained full queues and observed output blocking. These are
relative load regimes with measured variability, not guarantees that a fixed
rate always produces one exclusive queue state.

| Regime | Worker CPU increment A / B / C (s) | Runnable-delay increment A / B / C (s) |
|---|---|---|
| Quiet | 1.984 / 1.924 / 1.902 | 2.960 / 2.046 / 1.858 |
| Contended | 4.094 / 3.997 / 4.032 | 7.092 / 6.047 / 5.801 |
| Queue building | 6.093 / 6.087 / 6.088 | 9.018 / 9.988 / 9.287 |

All workers received CPU service and their actual `/proc/TID/schedstat`
runnable-delay counters advanced. `kernel.sched_schedstats` remained zero;
no kernel setting was changed. Queue-building sampled full-queue dwell was
17.609 / 8.990 / 6.053 s for ingress / B / C over an 18.790 s span. Dwell
holds each sampled state until the next observation, so it is an estimate,
not an exact scheduler-event interval. Counts include startup and final drain.

The new exact counter gate checked `cpu_ns`, `runnable_delay_ns`, `count`, and
`compute_cpu_ns` between consecutive observations of the same generation/stage.
There were 8,952 / 9,012 / 11,040 field comparisons, with **zero decreases** and
no clamping or tolerance. New generations are allowed to reset counters.
The [independent counter audit](../counter-audit-001/verification.json) also
detects the preserved 19,417 ns regression in the failed calibration campaign,
providing a negative control for this gate.

Snapshot joins compared 776 / 776 / 940 controller rows with exact producer
frames, with zero logged-field mismatches. The join covers identity, timestamp,
queues, held jobs and cost-sample age; it does not infer the producer's unlogged
completed counter. Completion journals independently establish request coverage
and the full-drain metric identities.

Raw observations, journals, logs and individual checks are under [quiet](quiet/),
[contended](contended/), and [queue_building](queue_building/). Source archives,
hashes, environment, commands and exits are preserved with this suite.
M3 is verified for this corrected implementation on the VM. M4 calibration
must be completed again on the corrected binary; policy-performance claims,
final report approval and the recorded demonstration remain later gates.
