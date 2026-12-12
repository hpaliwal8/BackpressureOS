# Frozen evaluation protocol — November 30, 2026

The December replication used the same workload design with fresh seeds, calibration and pilot data. All 630 held-out runs passed on the updated build. The results below describe the original November study. [December study and results](../results/vm-reevaluation-20261210-RpyVrITt/summary.md) · [November archive recheck](../results/startup-policy-recheck-20261210-LIXmESY6/archive-replay.json)

Current M3 correctness and workload diagnostics are recorded in
[correctness-004](../results/m3/correctness-004/verification.json) and
[pilot-002](../results/m3/pilot-002/report.md), after the terminal-counter fix.
M4's seven normal modes and two watchdog tests passed in
[integration-002](../results/m4-integration-002/summary.json); all 48 runs in
[calibration-003](../results/m4-calibration-003/selected-constants.json) passed.
The VM rebooted at 17:29:43 UTC; required evidence bytes were lost from
evaluation-002 run 190, and run 191 is partial. Evaluation-001/002 are retained
as interrupted engineering evidence. A fresh evaluation-003 preserves the
entire 630-workload design and order and launched at 17:42:10 UTC, after the
driver's documented between-run durability amendment. No held-out
effects were inspected in choosing this whole-study restart. It has now
completed all 630 runs and all 15 paired comparisons. Every primary and
paired-percentage unadjusted 95% interval includes zero; benefit is not
established, and equivalence or absence of an effect is not proved. The
[five-page report](../output/final-report/build-final-002/main.pdf) passed its
build and agent review gates. M6's actual Zoom recording, instructor access,
user review and submission remain open. Correctness checks alone do not
establish benefit.

## Measurement changes after the December replication

Current diagnostic pipeline runs bracket each healthy, live worker's
`/proc/TID/schedstat` CPU read with the last kernel counter before observation
began and the next counter after acquisition ended. Each enrolled worker must
have positive accounted service and a bracketed observation. The verifier
checks every available bracket, the order of intervals and counter continuity.
Revision 4 distinguishes in-place slice renewals from actual stops. Revision 5
also verifies CPU time added after a blocking stop at the prior interval's
weight. Terminal worker self-reads and edge samples lack live observation
brackets and are excluded from this comparison.

The allocation probe also checks every bracketed POSIX thread-clock sample
against the same worker's kernel execution counters. Across physical switches,
each continuously enrolled worker must retain its accumulated virtual time.
The check allows a forward wakeup adjustment and unsigned 64-bit wrap. In
each settled competition phase the probe counts fully observed, exhausted
1 ms grants ending in a physical switch and reports the median and 99th
percentile of their actual CPU service.

Pilot and held-out plans bind their selected static and frozen settings to the
four SHA-256 binary hashes in the calibration receipt. Preparation checks the
current build before creating a plan. Campaign startup, resume and offline
analysis check the embedded receipt against the frozen build.
[Live validation and archived gate checks](../results/solo-dispatch-fixes-20261211-ovGmoP60/summary.md)

New calibration plans use four phases. The most expensive stage follows C, A,
B, C, producing one scored change in each direction of the rotation. The
selector records the observed design after validating each manifest and its
scored windows. New pilot and evaluation plans require all three changes in
their calibration receipt. Historical plans retain their frozen design.
The current build passed all 48 four-phase calibration trials.
[Calibration and reanalysis](../results/eval-coverage-fixes-20261211-VdPUeuP8/summary.md)

Measurement revision 3 verifies every drained request against its final table
row and checks the finish timestamp against each sampled stage-C completion
count. Terminal observations must show the full request count at every stage.
The metric receipt hashes the final table and observation log along with the
manifest and journals. A contradiction suppresses both performance scores.
Revision 3 also checks the 1 ms slice bound in diagnostic kernel traces.
The CPU-allocation and validation results are recorded in the
[dispatch fix verification](../results/dispatch-fixes-20261211-MxuCIX4d/summary.md).

Measurement revision 2 introduced admission timing. The primary score still
counts time from each request's intended arrival until completion. A separate
`requests.admissions.csv` records when the generator first tried to enqueue
each request and when it succeeded. The benchmark holds these timestamps in
preallocated memory and writes them after the workload. An orderly failed
attempt has a blank admission time. Killing the benchmark can leave just the
header. The existing arrival and completion journals supply partial-run evidence.

The analyzer checks ID order and timing against arrivals and completions. It
reports intended-to-attempt delay, delay from the later of intended arrival and
the preceding admission to this attempt, and time spent entering the first
queue. The last interval includes acquiring the queue mutex and waiting for
space. A delay on one request can postpone later attempts by the serial producer.

The observer writes one frame for all three stages and the controller writes one
row per tick. Queue operations signal the consumer waiting for data or the
producer waiting for space on that queue. Current adaptive runs must reproduce
each qualified integer weight from the producer's measurements and the logged
estimator timestamp. Archived trials may only bound the estimator clock. Their
integration analysis reports the precision available.

The controller reports CPU time and elapsed time over the same interval, from
the start of its control loop through backend cleanup, final journal sync and
terminal acknowledgment. Campaign exports divide those two counters for the
controller CPU percentage. Historical trials with only a CPU total retain that
total and have no observed-span percentage. The corrected scheduler charges
weighted virtual time from each task's Linux execution-runtime counter.

The two archived performance campaigns used the earlier implementation. The
post-fix checks and their scope are recorded in the [validation evidence](../results/evaluation-fixes-20261211-ogFQkz2k/summary.md).

## Design and separation

All requests contain 3,600,000 operations, distributed across A/B/C as a
400,000-operation unit times rotating vectors (2,3,4), (4,2,3), (3,4,2).
The unit is fixed work, not a claim of exactly one CPU millisecond. Workers
share guest CPU 1; producer, observer, controller and finite runner use CPU 0.
Queues have capacity eight. Observation and control periods are 20 ms;
observation and BPF-publication expiry are separate 250 ms checks.
The integration gate checks the controller's recorded cadence and observation
expiry against these settings. For each matched producer frame it compares
the controller's queue counts, held counts, and stage sample ages. Each
stage's cohort transition must identify the first request of the cohort and
fall between that request's intended arrival and its recorded completion.

The three offered rates are 40, 105 and 160 requests/s. Their M3 labels are
quiet, contended and queue building, respectively. Quiet means lower load
and no observed full queue, not zero simultaneous runnable workers. The latest
105-request/s pilot occasionally filled its ingress queue; these are nominal
regime labels, and actual runnable/queue states must be reported. All
conditions replay identical bytes within each block/regime. Intended arrival
times include ingress waiting, and each request keeps its original cohort.
Within-phase arrival jitter is bounded at 10% of one interarrival interval;
the first arrival stays exactly on each phase boundary.

The campaign driver checks each distinct manifest against the frozen rate,
cohort count, phase boundaries, jitter allowance and per-stage work before
launch. The driver and offline analysis also check the first request and exact
start and end of every transition window against the frozen workload.

The November and December calibrations used two randomized blocks, three three-second phases, and four
candidates per family. Static candidates are (1000,1000,1000), (750,1000,1250),
(600,900,1500), and (1250,1000,750). Frozen multipliers are (1,1,1), (1,1,1.25),
(1,1,1.5), and (1,1,2). Within each family, divide a candidate's per-run primary
area by the same-block/regime first candidate's area; average these ratios
equally over regimes and blocks. Choose the smallest mean, breaking exact
ties by candidate index. This small grid is a calibrated control, not a claim
of globally optimal fixed weights. The constants are saved before the pilot
and held-out trials. The first calibration launch failed preflight because of
inherited CPU affinity; it launched no workload and is retained as
`results/m4-calibration-001`. The next campaign, `results/m4-calibration-002`,
stopped at attempt 42: its terminal worker CPU sample regressed by 19,417 ns.
The worker had read `/proc` before acquiring the state lock, then overwritten
a newer observer sample. The read was moved inside the lock. All data from
that campaign remain archived; it does not select the control constants.
The fresh post-fix calibration-003 completed all 48 runs and selected static
weights **600,900,1500** and frozen multipliers **1,1,1.25**. The
[selection receipt](../results/m4-calibration-003/selected-constants.md) records
the exact ranking and input hashes. Stage C's frozen factor is a constant 25%
measured-cost score bias, not a promised CPU share or latency change. No pilot
or held-out outcome selected these constants.

The diagnostic variance pilot uses three paired cost/full blocks per regime.
Pilot and evaluation use six three-second phases, hence five nonoverlapping
1.5-second transition windows per whole run. `scripts/plan_repetitions.py`
specifies the planning rule before the pilot: estimate the block count for an
approximate 95% half-width of 10% of cost-only mean area using paired-difference
SD, with a minimum of 10 and a maximum of 30. Use the maximum selected count
for every regime and contrast. This three-pair dispersion estimate is noisy;
it is a precision heuristic, not a power guarantee. H1/H3 variability is not
separately estimated by this pilot. Reaching the cap must be reported.
The [pilot repetition receipt](../results/m5-variance-pilot-001/repetition-plan.json)
selected the cap of **30 blocks per regime**. The contended formula requested
2,395 blocks; reaching the cap does not guarantee the target precision or
statistical power. The design therefore contains 30 × three × seven = 630
workloads. The fixed phase sequence starts with C expensive; its five scored transitions
favor A, B, C, A, then B. This is not a balanced sample of arbitrary transition
orders. Calibration's two scored transitions are A then B.

Calibration, pilot, and evaluation use disjoint manifest and random-order
seed domains (310000, 420000, 530000). Each plan stores its manifests, SHA-256,
binary hashes, runner-source hashes, configuration, condition order and block
count before execution. Held-out outcomes do not select workloads, constants,
sample sizes or exclusions.

## Comparisons and estimands

| Question | Treatment minus control |
|---|---|
| H1, cost adaptation | cost minus calibrated static |
| H2, live queue feedback | full minus cost |
| H2, dynamic versus frozen correction | full minus calibrated frozen |
| Mechanism control | equal bpos minus default Linux |
| H3, scheduling backend | full bpos minus full Linux nice |

Negative differences favor the treatment. Every condition runs the same
controller cadence and observation/logging configuration. Linux default runs
a dry full-policy controller to match computation and observation overhead;
it does not apply those computed weights. Nice uses discrete Linux priorities
with recorded readback. Numerical preference equality across these two
schedulers does not imply equal CPU service.

The primary outcome is the mean of a run's five clipped unfinished-request
areas, in request·ms, measured during the 1.5 seconds after each *offered*
cohort transition. Stage-local cohort delays explain behavior but do not shift
these windows. Independent interval clipping and event-sweep calculations
must agree; the full drained area must separately equal summed latency.

Each paired block is one statistical replicate. The analyzer resamples
whole-block differences 20,000 times with recorded deterministic seeds and
reports percentile 95% intervals. The reported relative effect is the mean
paired percentage change, not the percentage change of pooled means. Fifteen
regime/contrast intervals are unadjusted, exploratory intervals; they do not
provide familywise significance or prove the absence of a benefit. Report
effect sizes, intervals, sample counts and VM limitations together.

Per-run mean/p95/p99 latency and completed throughput are secondary outcomes.
CPU service, runnable-delay increments, queue dwell estimates, stage-local
cohort arrival, observation age, controller cadence and application timing
provide diagnostic explanations. Requests and transitions within a run are
never treated as independent experimental replicates.

The diagnostic tables label OS runnable time as sampled. They separately
give the exact fraction of the offered-to-drained interval during which at
least two requests were unfinished. This is an upper bound on opportunities
to choose between two stages with useful work. For each offered transition
and stage, the export records whether the leading request reached the stage
before the score window closed and how much window time remained. Each run
and group reports how many windows closed first. Learning a new cost requires
the worker to complete a computation after it starts.

## Overhead, integrity, and failure handling

Primary trials disable optional kernel ring-buffer events, consistently across
bpos modes; dedicated integration runs establish published-to-consumed tuple
linkage. Separate paired event-on/event-off runs estimate its whole-workload
impact. Controller CPU totals, update/readback durations, observed acquisition
duration and worker service are preserved. Separate task-CPU sampling and
BPF-runtime profiling trials must be labeled with their added instrumentation;
BPF program runtime excludes the rest of kernel scheduling cost. Observer
acquisition duration alone does not include CSV serialization or sleep/wakeup
overhead. No overhead component is assumed free or equated to total system cost.

Every run is finite and serial. Startup refuses an existing scheduler/pins;
source/binary/workload identity and actual worker policy/CPU are checked.
Normal completion requires the controller's terminal acknowledgment after
backend cleanup. On an abnormal controller exit, the finite runner terminates
workers, then detaches the loader; nice priorities therefore do not persist on
orphaned workload threads. Fault tests retain abnormal exit codes and are
separate from performance runs.

An incomplete, invalid or failed planned run stops execution and stays in the
record. No directory is overwritten, no failed pair is silently replaced,
and no completed-only score substitutes for a failed run. A comparison with
an unavailable planned pair is withheld. Any necessary code correction or
protocol change requires a new frozen plan and an explicit account of the
earlier attempt.

## Explicit analysis-only amendment and resume

This section records the interrupted evaluation-001/002 history. Its original
attempts remain preserved; the later reboot and whole-study restart below
supersede it as a performance sample.

[Evaluation-001](../results/m5-evaluation-001/plan.json) stopped after 111
attempted workloads at `b06-queue_building-nice`: 110 runs had been accepted,
and the last workload completed and cleaned up normally but failed a strict
integration-analysis check. Its
[original failure](../results/m5-evaluation-001/runs/b06-queue_building-nice/integration.json)
reported `nice_identity_or_readback_missing` for stage 0 at epoch 1168.
The original directory, raw data, frozen plan, and failed receipt remain
unchanged.

The correction narrowly accepts an explicitly logged backend liveness-check
skip at a corroborated worker exit. Immediately subsequent healthy frames
must establish that the same worker completed its requests and that final
computation preceded update completion. A missing priority readback remains
missing; the correction does not invent a measurement or broadly waive nice
identity/readback checks.

[Evaluation-002](../results/m5-evaluation-002/plan.json) records this change as
an analysis-only amendment, including old/new validator hashes and original-run
provenance. Plan SHA-256:
`a96002cedfab4fd7fbd6a40caf1be00e108e3609f503602a43631a7a811c619a`.
Its [amendment receipt](../results/m5-evaluation-002/amendment-verification.json)
records physical copies and uniform revalidation of all 111 attempted
workloads, unchanged raw hashes and completion metrics, and the original
failed validation retained. The same 630 specifications, condition order,
30-block sample count, manifests, selected constants, and runtime binaries
remain. No workload was excluded or rerun, and no held-out effect estimates
were inspected to make the amendment.

The [uniform reanalysis audit](../results/m5-evaluation-001-analysis-amendment-001/summary.json)
records 111 amended passes, one accepted lifecycle skip, no reruns, and no
computed effect estimates. It also records unchanged original files and
archived-source checks; the original rejection remains separately available.

Independent provenance review passed, checking 2,299 raw-file hashes and all
seven frozen helper identities. Execution resumed at run 112,
`b06-queue_building-full`, under evaluation-002. The amendment changes analysis
only; it is not a new workload campaign or a performance result. Block 6
straddles the validation pause, creating an additional possible within-block
temporal confound. All 30 blocks remain in the primary analysis, and execution
records preserve the interruption timing. The original evaluation-001 must
not be resumed or rewritten.

A second supervisor interruption occurred during run 119, `b06-quiet-cost`.
The unprivileged supervisor's tool session returned 143; its signal source was
not independently logged. The finite root runner completed and cleaned up
normally, and its missing integration receipt was generated with the same
frozen validator and passed. The workload was retained without a rerun.
[The interruption receipt](../results/study-002/supervisor-interruption.json)
and [detached supervisor launch](../results/study-003/launch.json) record resume
at run 120 under the unchanged evaluation-002 plan. This adds execution
provenance, not another analysis/design amendment. Both pauses occurred in
block 6; retain all 30 blocks and report both temporal interruptions.

## Reboot recovery and whole-study restart

Recovery around 17:31 UTC observed a VM boot at 17:29:43. Evaluation-002's
status still listed 190 accepted runs, but run 190 (`b10-contended-frozen`)
had zero-byte integration, copied manifest, weights, analysis, and source
evidence. Run 191 (`b10-contended-nice`) was partial. The accepted count is
not sufficient evidence after those integrity failures. Their cause is not
established by the preserved artifacts.

The [completed reboot audit](../results/reboot-audit-001/audit-summary.json)
found 188 intact runs. Run 189 (`b09-quiet-equal`) lost derived files while its
raw data remained valid; run 190 is corrupt and run 191 incomplete. None is
carried over into the new performance sample.

The entire interrupted study, including evaluation-001/002 and their earlier
amendments and pauses, is retained as incomplete engineering evidence. Do not
repair damaged files, replace a few runs, pool the surviving prefix into the
final sample, or select exclusions by observed performance. No held-out effect
estimates were inspected. The new study restarts all 630 workloads because the
old study no longer has the required intact evidence.

[Evaluation-003](../results/m5-evaluation-003/plan.json) preserves identical run
specifications, randomized order, configuration, 30-block sample count,
calibration-selected constants, and four runtime binaries. Six helpers,
including the integration validator, remain unchanged. Before the first new
workload, the campaign driver was amended to flush plan/manifests before
launch and raw evidence after each finite workload/analysis, then atomically
publish progress before starting the next workload. Resume checks raw input
and archived helper hashes. Thirteen offline durability tests passed; this
changes inter-run I/O/spacing but no measured-workload command or implementation.
Guest `fsync` cannot guarantee durability if the host/storage stack fails to
honor it.

The final plan SHA-256 is
`7c903bd4f11d38f539d4752a6dbe3e373d6e3c4a1ccc0b79649c70549695a14e`;
the driver SHA-256 is
`5fca2693fbf9c4b8ad0b511e704af5a1afc47a3931cfb6b8dbee0ceb037bf808`.
The earlier preparation plan is preserved separately and is not the final
freeze. [Launch](../results/study-004/launch.json) occurred at **17:42:10 UTC**
through detached `study-004/driver.py`, recorded PID 4562. No prior observations
are reused. Post-reboot
[Linux smoke](../results/smoke/run-20261130T173257Z-ZiEcui/run/verification.json)
and [integration analysis](../results/smoke/run-20261130T173257Z-ZiEcui/integration.json)
passed with clean teardown. Publication also passed. The first post-reboot
allocation series failed a strict freshness gate; it and its diagnosis remain
preserved, while the complete clean three-trial repeat passed unchanged gates.
The [actual terminal rehearsal](../results/demo/rehearsal-001/verification.json)
passed 1,500 requests, full integration and cleanup in 17.76 s; its cast is not
a Zoom recording. Evaluation-003 subsequently completed all 630 intact passing
receipts and all 15 paired comparisons; the
[driver receipt](../results/study-004/verification.json) passed at 21:28:25 UTC.
See the [completed M5 record](VALIDATION.md#november-30-m5-complete-fresh-evaluation-and-analysis)
for source tables, latency CDFs, diagnostics, overhead, and trace artifacts.
The statistical design above was not changed after observing these outcomes.
M6 remains open for final deliverables, actual Zoom/access, and review.

These are ARM64 VirtualBox guest measurements. Affinity is controlled inside
the guest; host scheduling, frequency, contention and shared resources remain
external sources of variation. Reproduction uses the archived source/binaries'
hashes, matching kernel tree, exact manifests and saved commands, rather than
assuming that an uncommitted checkout identifies a unique implementation.
