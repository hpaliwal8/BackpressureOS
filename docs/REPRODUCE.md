# Reproducing the finite experiments

For the results in the course report, use the verified study guide. It covers restoring the measured implementation, building the scheduler, running the live workload and reproducing the paired table from raw data. The offline replay matched the published CSV byte for byte. [Current reproduction guide](../results/vm-final-eval-20261211-tGsDKmev/REPRODUCE.md) · [Replay receipt](../results/vm-final-eval-20261211-tGsDKmev/reproduction/verification.json)

## Archived development and recovery instructions

This document describes the November 30 checkout and evidence. M0–M4 passed
on the recorded ARM64 Ubuntu VM before a 17:29:43 UTC reboot. Recovery found
required evidence missing its bytes in evaluation-002 run 190 and a partial
run 191, despite 190 accepted status records. The entire interrupted
evaluation-001/002 study is retained as incomplete engineering evidence and
superseded as a performance sample. A fresh evaluation-003 preserves the same
630 specifications, order, sample count, constants, and four binaries. Six
other helpers remain unchanged; the campaign driver gained between-run
durability checks before the final freeze. Evaluation-003 launched at
17:42:10 UTC and completed all 630 planned runs. No prior observations were
reused and no held-out effects were inspected before choosing the restart;
the whole-study restart is based on integrity loss, not selected run outcomes.
Post-reboot Linux smoke, publication, the complete clean allocation repeat,
and the real terminal rehearsal passed. The rehearsal is not a Zoom recording.
The analysis and driver receipts are complete: all 15 paired comparisons have
30 blocks, and every primary/paired-percentage unadjusted 95% interval includes
zero. Benefit is not established; equivalence or absence of an effect is not
proved. The [five-page report](../output/final-report/build-final-002/main.pdf)
passed its build and agent visual/content review gates; real Zoom, access, and
user review remain pending. See [VALIDATION.md](VALIDATION.md) for the receipts
and [DEMO_RUNBOOK.md](DEMO_RUNBOOK.md) for the later demonstration.

Preserve the frozen runtime artifacts and original evidence. For a new study,
run validation serially and avoid overlap with other experiments or builds.
Use a separate checkout for rebuilds. Every `NEW` output name must be replaced with a fresh name;
keep failed attempts and original raw files intact. Existing campaigns must
retain their frozen source, binaries, manifest bytes, constants, and order.

## Environment and artifact identity

The verified guest is ARM64, with six guest CPUs, kernel `7.0.0-43-generic`,
and matching Ubuntu source package `7.0.0-43.43`. Workers share CPU 1; arrival,
controller, and runner activity use CPU 0. Available CPU IDs are checked before
launch. A host with different affinity or kernel behavior is a new environment,
not a reproduction of the recorded VM merely because compilation succeeds.

Current runtime artifacts are frozen in the
[calibration-003 plan](../results/m4-calibration-003/plan.json) and
[fresh evaluation-003 plan](../results/m5-evaluation-003/plan.json):

| Artifact | SHA-256 |
|---|---|
| `target/release/bpos-benchmark` | `2209a97fe0415718885486e442867da74a015e3933afd0bd54363cf50350b7e9` |
| `target/release/bpos-controller` | `0dfad10c1f41931a1e5d14b4eb6305d51b4ba2b04a43825b9ca58e42b7ea045c` |
| `crates/bpos-loader/target/release/bpos-loader` | `4449e0465930b69f959a4c61084c9937c7b670b62b4da4807d48d472db931e91` |
| `bpf/build/scx_bpos.bpf.o` | `c6b8eca1485358de28f3315585da896109a4af08baa981e37fcaf1cfe2aaa53d` |

Calibration plan SHA-256:
`4ced8e42b002f73f6e6fc802e7e21e9f065ead2eaeaee8727c241e7441d47905`.
Original evaluation-001 plan SHA-256:
`a98d0fc4f3a1c8a68ad61b3e614fe1969cb956bd8380e4deeebd68ce0191c910`.
Analysis-only [evaluation-002 plan](../results/m5-evaluation-002/plan.json) SHA-256:
`a96002cedfab4fd7fbd6a40caf1be00e108e3609f503602a43631a7a811c619a`.
Final evaluation-003 plan SHA-256:
`7c903bd4f11d38f539d4752a6dbe3e373d6e3c4a1ccc0b79649c70549695a14e`.
The plans contain their seven frozen driver/helper source hashes.
The analysis-only amendment records the old/new analysis source hashes and
its provenance explicitly, without rewriting either original plan or a prior
receipt. The four runtime artifact hashes above remain unchanged.
Evaluation-003 separately records the pre-launch durability amendment to
`scripts/run_campaign.py`, SHA-256
`5fca2693fbf9c4b8ad0b511e704af5a1afc47a3931cfb6b8dbee0ceb037bf808`.
The six other helper hashes, including the corrected integration validator,
match evaluation-002. The earlier preparation plan is retained under
`results/m5-evaluation-003/preparation-history/`; it is not the final frozen plan.
Per-run
`source-sha256.json`, `binary-sha256.json`, environment data, and verification
receipts retain the inputs actually used. The source snapshot includes local
changes; a Git revision alone does not identify the experiment.

The workspace selects Rust `stable`, not an immutable compiler release. Preserve
the recorded tool versions and artifact hashes when comparing evidence; a new
build is not promised to be byte-identical across toolchains or build paths.
Historical M0/M1/M2 evidence retains its original identities. Current mechanism
reverification is under `results/current-backend-001/`; do not substitute current
hashes into an older receipt.

The review fixes change the benchmark, controller, and runner sources. Use a
fresh plan for runs with those changes. Archived trials retain the source and
binary hashes under which they were run.

The December 4 verifier checks observation age at the start of the backend
update. It accepts 629 archived evaluation-003 runs and withholds the quiet
full-versus-frozen comparison. The other 14 estimates match the November 30
analysis. The variance pilot still selects 30 blocks with recomputed metrics
from checkpointed raw traces.
[Evaluation recheck](../results/review-fixes-20261204-jMot0g/archived-evaluation-recheck.json) · [Pilot recheck](../results/review-fixes-20261204-jMot0g/repetition-plan.json)

## Build and smoke, after the campaign finishes

Install the Linux build prerequisites described in the historical
[kernel setup instructions](SCHED_EXT.md), including the matching kernel tree,
Clang/LLVM BPF tools, libelf, libbpf, bpftool, and Rust. Set `LINUX_TREE`
to a disposable source checkout matching the kernel reported by `uname -r`.

```bash
cd /home/vboxuser/BackpressureOS
: "${LINUX_TREE:?Set LINUX_TREE to the matching Linux source checkout}"
export LINUX_TREE
make check-kernel
make build bpf loader
make test
make lint
make smoke
```

`make bpf` copies the project C source and wire header into the disposable
matching tree's `tools/sched_ext/` directory and uses its build machinery; it
does not modify the kernel Makefile. `make build` builds the workspace including
`weight-probe`; the separate loader requires `make loader`.

The revised smoke script performs no build and must run without sudo. It checks
for all five artifacts before generating work, because the finite runner's
evidence capture hashes the weight probe, loader, and BPF object even for Linux.
It creates a unique `results/smoke/run-<UTC>-<suffix>/` directory, a 90-request
manifest (20 requests/s, three 1.5-second phases, 400,000 operations per nominal
unit), and a finite `linux` run with capacity 8 and a 30-second timeout. The
nominal unit is a fixed operation count, not a measured millisecond. Inspect:

- `workload.csv` and `workload.json` for the intended work and generation metadata;
- `run/verification.json` for process exits and cleanup;
- `run/analysis.json` for complete manifest coverage and finite-trace metrics;
- `integration.json` for the independent logged-field checks and limitations.

The post-reboot smoke ran successfully in
[run-20261130T173257Z-ZiEcui](../results/smoke/run-20261130T173257Z-ZiEcui/run/verification.json),
with [passing integration analysis](../results/smoke/run-20261130T173257Z-ZiEcui/integration.json)
and clean teardown. Its console log is
[post-reboot-smoke.log](../results/study-003/post-reboot-smoke.log). This Linux
check does not establish post-reboot BPF behavior or a performance benefit.
Prior M3/M4 receipts validate their explicitly recorded runs.

## One finite integrated run

Generate a manifest only into a new path, or replay an existing manifest without
editing it. For example, after the campaign is quiescent:

```bash
cd /home/vboxuser/BackpressureOS
/usr/bin/python3 scripts/workload_manifest.py \
  --output results/replay-NEW.csv --ops-per-ms 400000 \
  --rate 105 --phase-seconds 3 --phases 6 \
  --seed 506 --jitter-fraction 0.1
/usr/bin/python3 scripts/run_pipeline.py \
  --manifest results/replay-NEW.csv --output results/linux-NEW \
  --mode linux --capacity 8 --worker-cpu 1 --control-cpu 0 --timeout 90
```

Use ordinary administrator authentication from a terminal for BPF and nice
trials. Run only a trusted checkout with sudo. The runners import Python modules
and execute binaries from the checkout, so a passwordless rule for a
user-writable script or interpreter invocation grants root access to its owner.
On the development VM, move the old `backpressureos-pipeline` and
`backpressureos-validation` drop-ins out of `/etc/sudoers.d` as an administrator,
then validate the resulting policy with `sudo visudo -c`.

```bash
/usr/bin/sudo /usr/bin/python3 /home/vboxuser/BackpressureOS/scripts/run_pipeline.py \
  --manifest /home/vboxuser/BackpressureOS/results/replay-NEW.csv \
  --output /home/vboxuser/BackpressureOS/results/full-NEW \
  --mode full --capacity 8 --worker-cpu 1 --control-cpu 0 --timeout 90 \
  --static 600,900,1500 --frozen 1,1,1.25 --diagnostics
```

Run the campaign and capture wrappers from a terminal as the ordinary user.
`sudo -v` can prime the standard sudo credential cache in that terminal.
The runner preflight checks that both requested CPUs are available. The
wrappers explicitly give the child CPUs 0/1.

| Runner mode | Controller policy and backend |
|---|---|
| `linux` | Full policy calculated with dry backend; workers retain Linux scheduling. |
| `equal` | Equal BPF weights. |
| `static` | Configured static BPF weights after fresh-sample qualification. |
| `cost` | Measured-cost BPF weights, without live queue correction. |
| `frozen` | Measured cost times fixed stage multipliers; costs and smoothing still adapt. |
| `full` | Measured cost times bounded live queue correction through BPF. |
| `nice` | The full policy through Linux nice, without attaching `bpos`. |

All configurations retain startup, stale-observation, and terminal safety
behavior. Ordinary integrated runs require the controller's terminal
acknowledgment. Explicit fault cases intentionally violate normal success gates
and must remain outside performance summaries.

The runner records commands, source/binary/manifest identities, state samples,
worker enrollment, exits, intended arrivals, completions, observations, stage
transitions, controls, and cleanup. It refuses an active scheduler or conflicting
experiment lock. Root runs also refuse existing project pins. It owns only its
children, telemetry inode, attachment, and pins; investigate a refusal or failed
cleanup instead of deleting unknown resources. The raw event stream added by
`--diagnostics` demonstrates consumed BPF controls. Ordinary campaigns omit
these kernel ring events while retaining 20 ms observations and CSVs.

## Regenerating finite-trace analysis

These commands read saved data and write new analysis files. Create the output
directory first, keeping it separate from original receipts:

```bash
mkdir results/reanalysis-NEW
/usr/bin/python3 scripts/analyze_pipeline.py \
  --manifest results/m4-integration-002/full/manifest.csv \
  --arrivals results/m4-integration-002/full/requests.arrivals.csv \
  --completions results/m4-integration-002/full/requests.completions.csv \
  --window-ns 1500000000 --output results/reanalysis-NEW/pipeline.json
/usr/bin/python3 scripts/analyze_integration.py \
  --run results/m4-integration-002/full \
  --output results/reanalysis-NEW/integration.json
```

The primary is each run's mean clipped unfinished-request area over 1.5-second
windows beginning at arrival-phase transitions. Integer nanosecond arithmetic
includes requests carried into or out of each window. Complete coverage is
checked against the manifest, including duplicate/unknown/missing IDs and
truncated intended-arrival logs. Full-drain area must equal summed request
latencies. Incomplete or invalid traces retain null normal primary/secondary
performance summaries; their nonzero analysis exit is meaningful evidence.

`analyze_integration.py` additionally checks logged source/controller coherence,
counter monotonicity, observation freshness, worker identity, actual runtime
policy/CPU, terminal handshake, queue and runnable behavior, and optional kernel
consumption. `passed` and `full_integration_verified` are separate fields:
ordinary non-diagnostic BPF runs cannot independently establish kernel
consumption. Logged-field coherence is not an exhaustive proof of every payload
field or possible interleaving; see [TELEMETRY.md](TELEMETRY.md).

## Calibration and the frozen evaluation

All 48 runs in [calibration-003](../results/m4-calibration-003/plan.json) passed.
Selection chose static `600,900,1500` and frozen `1,1,1.25`. For each family,
each candidate's primary was divided by its same-block/regime index-zero
reference, then the six ratios were averaged; ties break by candidate index.
The selected normalized means were 0.989440 and 0.985421. These small-sample
calibration scores are not held-out effects or proof of optimal constants.
The selector validates every planned run and archived inputs before selecting:

```bash
/usr/bin/python3 scripts/select_calibration.py \
  --plan results/m4-calibration-003/plan.json \
  --output results/reanalysis-NEW/selected-constants.json
/usr/bin/python3 scripts/plan_repetitions.py \
  --plan results/m5-variance-pilot-001/plan.json \
  --output results/reanalysis-NEW/repetition-plan.json
```

The variance pilot used three cost/full pairs per regime. Its prespecified
precision heuristic selected the cap of 30 blocks: the contended formula
requested 2,395 blocks. Thus the 30-block design does not guarantee the target
precision or statistical power. It applies the same count to all comparisons;
H1/H3 variances were not estimated separately.

The evaluation design freezes 30 blocks × three regimes × seven modes, or
630 runs. Every block/regime reuses identical manifests across modes, with
randomized mode order. Rates are 40, 105, and 160 requests/s; each run has six
3-second phases, 400,000 operations per nominal unit, 0.1 arrival jitter,
capacity 8, and a 90-second timeout. The regime names are nominal labels:
the M3 contended pilot occasionally filled queues, and actual states must be
reported. No held-out outcomes are used to select constants or run counts.

The following evaluation-001/002 history is superseded as a performance sample
by the whole-study restart described below. Its receipts and remaining raw data
are retained as engineering evidence.

The [evaluation-001 stop receipt](../results/m5-evaluation-001/campaign-status.json)
records 110 accepted runs and `failed_run: b06-queue_building-nice`; all 111
attempted workload directories remain. The final workload's normal lifecycle
receipt passed, with cleanup complete, scheduler disabled, and no remaining
pins. Its strict integration analysis failed with
`nice_identity_or_readback_missing` for stage 0 at epoch 1168. The correction
addresses that nice lifecycle analysis false positive; it does not change the
benchmark, controller, loader, or BPF object.

Evaluation-002 is a separately documented analysis-only amendment. Its
[verification receipt](../results/m5-evaluation-002/amendment-verification.json)
records physical copies and uniform revalidation of all 111 attempts, unchanged
raw hashes and completion metrics, and preservation of the original failed
validation. One corroborated worker-exit readback skip is explicit; no priority
readback is fabricated. The same 630 specifications, randomized order, 30
blocks, selected constants, and binaries remain. No attempted workload was
rerun or omitted, and no held-out effect estimates have been inspected or used.
Independent provenance review passed, checking 2,299 raw-file hashes and all
seven frozen helper identities. Execution resumed at run 112,
`b06-queue_building-full`, with 519 new workloads initially remaining. Block 6
straddles the pause, a possible within-block temporal confound
to report while retaining all 30 blocks. See the
[dated status](VALIDATION.md#november-30-m5-pause-and-analysis-only-amendment).

A later [supervisor interruption](../results/study-002/supervisor-interruption.json)
returned tool-session status 143 during run 119, `b06-quiet-cost`; the signal
source was not independently logged. The finite root runner completed with
all child exit codes zero and clean teardown. The missing integration receipt was
generated with the same frozen validator and passed; the workload was not
rerun. The [detached supervisor launch](../results/study-003/launch.json) records
resume at run 120 under the same evaluation-002 plan, with output retained in
[study-003/execution.log](../results/study-003/execution.log). No new plan or
analysis/design change was needed. Both interruptions are within block 6 and
remain explicit temporal-confounding limitations, with all runs retained.

Recovery after the 17:29:43 UTC reboot found run 190,
`b10-contended-frozen`, missing required evidence bytes: its integration,
copied manifest, weights, analysis, logs, and source files were zero length.
Run 191, `b10-contended-nice`, was partial. The old status file's 190 accepted
records cannot override these failed integrity checks. Preserve what remains
of both old study directories without reconstructing or replacing damaged
files. The corruption mechanism is not established by these observations.

The [reboot audit](../results/reboot-audit-001/audit-summary.json) refines the
old prefix to 188 intact runs, run 189 with lost derived files but valid raw
data, run 190 corrupt, and run 191 incomplete. Evaluation-003 starts the entire
630-workload study afresh. Its specifications, order, configuration, 30-block
count, selected constants, and four binary hashes match evaluation-002.
Six helpers, including the integration validator, are unchanged. The campaign
driver now flushes the plan/manifests before launch, flushes raw evidence after
each completed workload/analysis, then atomically publishes progress before
the next workload. Resume validates raw input and archived helper hashes.
Thirteen offline durability tests passed; the recorded
[Python suite](../results/post-reboot-backend-002/python-tests.log) passed 113
tests overall. This adds inter-run I/O/spacing, and guest `fsync` cannot ensure
durability if the host/storage stack does not honor it.

No held-out effects were inspected and no prior observations are selected or
pooled into the new study. The final plan was frozen and
[launched at 17:42:10 UTC](../results/study-004/launch.json) by detached
`results/study-004/driver.py`, recorded PID 4562; its logs are under `study-004/`.
Do not treat that historical PID as ownership proof for a future process.
Post-reboot smoke and publication passed. The first allocation series failed
because a 264.598 ms publication gap produced 15 expired reads; concurrent
package installation may have contributed, but causation is unproven. Preserve
its [diagnosis](../results/post-reboot-backend-001/steps-failure-diagnosis.json)
and all trials. The [clean repeat](../results/post-reboot-backend-002/steps/verification.json)
reran all three trials with unchanged criteria and passed, worst error
0.415108 percentage points. The [real rehearsal](../results/demo/rehearsal-001/verification.json)
passed 1,500 requests, full integration and cleanup in 17.76 s; the actual cast
is not Zoom. See the
[dated recovery record](VALIDATION.md#november-30-vm-reboot-and-whole-study-restart).

`prepare_campaign.py --role calibration|pilot|evaluation` generates new frozen
plans; `run_campaign.py --plan PATH` serializes their finite runners. Review a
new plan before executing it. On resume, the driver checks each checkpointed
run's receipts and raw hashes in frozen plan order. Missing or changed evidence
stops the campaign, and newly verified successes append to the existing
checkpoint. Campaign analysis checks both saved receipts against each run's
checkpoint and verifies the raw input hashes before accepting recomputed
metrics. Do not edit a frozen plan or replace a failed run to continue it.
An explicit analysis-only amendment is a separate provenance record, not a
silent overwrite or an exception that permits outcome-dependent exclusions.
Calibration-003 supplied the November study after the calibration-001
preflight failure and the calibration-002 terminal-counter race. For a new
pilot or evaluation, pass a four-phase selection for the same binaries to
`--constants`. [Current build's selection](../results/eval-coverage-fixes-20261211-VdPUeuP8/calibration/selected-constants.json)

## Campaign analysis, figures, and report

The November 30 analysis recorded 630 usable runs and 15 contrasts at the time
of execution. The December 4 recheck accepts 629 and reports 14 contrasts.
Every available primary and paired-percentage interval includes zero. Use
evaluation-003 for the available held-out estimates and retain evaluation-001/002
as interrupted trials. [Original driver receipt](../results/study-004/verification.json) · [Original analysis](../results/m5-evaluation-003/analysis/analysis.json) · [Freshness recheck](../results/review-fixes-20261204-jMot0g/archived-evaluation-recheck.json)

| Completed artifact | Preserved path |
|---|---|
| Run metrics and paired effects | [analysis/](../results/m5-evaluation-003/analysis/) |
| Report effect figure and secondary summaries | [report-figures/](../results/m5-evaluation-003/report-figures/) |
| Latency CDFs and CSVs | [latency-distributions/](../results/m5-evaluation-003/latency-distributions/) |
| Run/group diagnostics and stage cohort lags | [diagnostics/](../results/m5-evaluation-003/diagnostics/) |
| Predefined first-block illustration | [pipeline-trace/](../results/m5-evaluation-003/pipeline-trace/) |
| Overhead analysis | [m5-overhead-001/analysis/](../results/m5-overhead-001/analysis/) |
| Post-reboot allocation plot and reanalysis | [cpu-share.png](../results/post-reboot-backend-002/steps/cpu-share.png), [reanalysis.json](../results/post-reboot-backend-002/steps/reanalysis.json) |

The commands below regenerate analysis into new locations. Numerical analysis
uses Python's standard library; plots require Matplotlib. The actual plotting
environment used Python 3.14.4 and Matplotlib 3.10.8, with dependencies preserved
in [analysis-requirements.txt](../results/post-reboot-backend-001/analysis-requirements.txt).
Use a new environment and retain its interpreter/dependency identity. The
older weight-step plotting requirements belong to their historical run.

```bash
python3 scripts/analyze_campaign.py \
  --plan results/m5-evaluation-003/plan.json \
  --output results/evaluation-analysis-NEW --seed 20261130 --resamples 20000
python3 scripts/report_figures.py \
  --analysis results/evaluation-analysis-NEW/analysis.json \
  --output output/final-report/figures-NEW
python3 scripts/plot_latency_distributions.py \
  --analysis results/evaluation-analysis-NEW/analysis.json \
  --plan results/m5-evaluation-003/plan.json \
  --output results/latency-distributions-NEW
python3 scripts/summarize_diagnostics.py \
  --analysis results/evaluation-analysis-NEW/analysis.json \
  --plan results/m5-evaluation-003/plan.json \
  --output results/diagnostics-NEW
python3 scripts/plot_pipeline_trace.py \
  --run results/m5-evaluation-003/runs/b01-queue_building-full \
  --output output/final-report/trace-NEW \
  --label 'Predefined first held-out block; descriptive trace'
```

Campaign analysis produces machine-readable run and paired-effect tables,
bootstrap intervals, and figures using whole paired blocks as the resampling
unit. Missing or failed planned pairs suppress the affected comparison; no
completed-only estimate is silently substituted. The first-block trace above
is an explicit descriptive selection, not the best observed result. Plotting
must retain its selection rule, source hashes, and instrumentation limits.
Latency curves average the 30 whole-run empirical CDFs per condition; they are
descriptive curves without confidence bands, not pooled-request percentiles.
Diagnostics cover all 630 runs and all 21 regime/mode groups. The trace remains
an illustration selected by block/regime/mode before outcomes were examined.

The [overhead analysis](../results/m5-overhead-001/analysis/analysis.json) passed.
Its recorded integration context is null; the separate M4 integration receipts
remain available. To regenerate this standalone analysis:

```bash
python3 scripts/analyze_overhead.py \
  --runs results/m5-overhead-001 \
  --output results/overhead-analysis-NEW --seed 20261130 --resamples 20000
python3 scripts/build_report.py --output output/final-report/build-NEW
```

The report builder defaults to `output/final-report/source/main.tex`, verifies
the pinned Tectonic 0.17.0 ARM64 musl archive, records commands and source hashes,
checks US Letter and at most five pages, and renders every page for visual
review. The archive SHA-256 is
`b10954a95404f3ab2328d2fa59a5ebab8e657f893fab096f98be8db7c0c979b8`.
It uses cached resources by default; `--allow-resource-download` explicitly
permits bundle resources and records cache metadata before and after. A
successful compiler exit still leaves visual review pending. The current
[build-final-002 receipt](../output/final-report/build-final-002/verification.json)
passes with five US Letter pages. Its subsequent
[visual-review sidecar](../output/final-report/build-final-002/visual-review.json)
records all five pages inspected, and the
[independent review](../results/study-004/report-independent-review.json)
passes content consistency and layout checks. These reviews refer to PDF
SHA-256 `6474722988d8ea6b58f0f38392448532616b3ce37619ba8b342131428e80a98a`.
The original build receipt's pending-visual flag describes compilation time;
the later sidecar records completion. User technical review remains pending.

This command records the inputs to the November 30 package. Reproducing that
package requires the corresponding frozen checkout and binaries.

```bash
python3 scripts/package_delivery.py \
  --report-build output/final-report/build-final-002 \
  --demo results/demo/rehearsal-001 \
  --evaluation results/m5-evaluation-003 \
  --output output/final-delivery-NEW
```

Use a new destination for each package. The November 30 package preserves the
source, raw evidence including failed attempts, report, previews, and hashes.
Its generated `raw-evidence.tar.gz` remains in the local delivery directory.
Individual experiment records are tracked under `results/`. A new final
package requires a completed evaluation under the current verifier.
[Delivery receipt](../output/final-delivery-001/DELIVERY_STATUS.json) · [Package checksums](../output/final-delivery-001/SHA256SUMS)

After the campaign, the optional `demo_capture.py` command in the
[demo runbook](DEMO_RUNBOOK.md) creates a genuine finite terminal rehearsal
from live saved CSVs and scheduler state. Its asciicast is not a Zoom recording.
The real recording, duration/readability/audio review, accessible Zoom URL,
instructor access, and user review remain separate submission gates. Nothing
in these commands publishes the checkout or submits the project.
The [read-only access check](../results/m6-access-check-001/verification.json)
returned GitHub 404 through the connector. It leaves repository/instructor
access unverified, does not prove the private repository absent, and made no
sharing changes. The final report has passed agent review; local delivery
packaging and the external submission gates remain separate. A terminal cast
cannot satisfy the real Zoom requirement.
