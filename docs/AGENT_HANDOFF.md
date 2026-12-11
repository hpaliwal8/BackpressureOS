# BackpressureOS: agent handoff and implementation milestones

Prepared November 30, 2026 for Hitansh Paliwal's Ubuntu VS Code Remote SSH agent.

The December 4 freshness recheck accepted 629 of the 630 evaluation-003 runs.
It withheld the quiet full-versus-frozen comparison after epoch 899 of
`b25-quiet-frozen` used a 312.204 ms-old observation against a 250 ms limit.
The other 14 estimates matched the November 30 analysis.
[Freshness recheck](../results/review-fixes-20261204-jMot0g/archived-evaluation-recheck.json)

December 9 validation confirmed the frozen-workload and single-CPU capacity
checks. Three fresh weight-step trials passed. Two live controller runs
recorded distinct tick and actuation times, with 219 first-read delay intervals
verified against the kernel traces. Reanalysis of evaluation-003 reproduced
the same 14 eligible comparisons. [Verification and raw evidence](../results/measurement-verification-20261209-jQkC7oLA/verification.json)

On December 10 the updated controller passed the startup probes, all nine
live fault and restart cases, and fresh 90-request trials with the full BPF
and nice backends. The BPF trace recorded 625 kernel events with zero drops.
The held-out performance estimates come from the earlier controller binary.
[Policy validation and raw receipts](../results/startup-policy-recheck-20261210-LIXmESY6/verification.json)

**Continuation status:** M0–M2 were subsequently completed in this checkout on
November 30. See [the appended validation record](VALIDATION.md#november-30-m0m2-continuation)
and [the publication protocol](WEIGHT_PUBLICATION.md). The original baseline
description below is preserved as historical handoff context. Current M3
verification passes in correctness-004 and pilot-002 after fixing a real
terminal-accounting race and adding exact counter-regression checks; see the
[current M3 validation record](VALIDATION.md#november-30-m3-revalidation-after-terminal-accounting-fix),
[counter audit](../results/m3/counter-audit-001/verification.json), and
[updated pilot report](../results/m3/pilot-002/report.md). M4 now passes on the
corrected binary in [integration-002](../results/m4-integration-002/summary.json)
and [calibration-003](../results/m4-calibration-003/selected-constants.json):
static weights are 600/900/1500 and frozen multipliers are 1/1/1.25. Earlier
failed attempts remain preserved.

**November 30 completion status:** fresh evaluation-003 completed all **630/630**
planned runs, and [analysis](../results/m5-evaluation-003/analysis/analysis.json)
reports 630 usable runs, no issues/failures, and all 15 paired comparisons.
The [driver receipt](../results/study-004/verification.json) passed at 21:28:25 UTC.
Every primary and paired-percentage unadjusted 95% interval includes zero;
benefit is not established, and equivalence or absence of an effect is not
proved. All 30 paired blocks are retained per comparison. M5 execution and
analysis are complete. The [final report](../output/final-report/build-final-002/main.pdf)
passed the five-page US Letter build gate and agent visual/content review;
M6 remains open for a real Zoom recording, verified instructor access, and
user review. The planned package is `output/final-delivery-001`; its generated
`DELIVERY_STATUS.json` will record packaging success or failure. Packaging is
not yet verified at this documentation freeze.
The [access check](../results/m6-access-check-001/verification.json) returned
GitHub 404 through the connector, which leaves access unverified rather than
proving the repository absent. No sharing changes were made. See the
[completed M5 record](VALIDATION.md#november-30-m5-complete-fresh-evaluation-and-analysis)
for effects, latency CDFs, diagnostics, overhead, and trace paths.
The [final report record](VALIDATION.md#november-30-final-report-and-local-delivery-status)
links the exact PDF hash, build and review receipts.

**Preserved M5 recovery history:** the VM rebooted at 17:29:43 UTC, observed during recovery
around 17:31. Evaluation-002's status retained 190 accepted records, but run
190 (`b10-contended-frozen`) has zero-byte required evidence, including the
integration, manifest, weights, analysis, and source files. Run 191 is partial.
The [reboot audit](../results/reboot-audit-001/audit-summary.json) found 188
intact runs; run 189 lost derived files while its raw data remained valid,
run 190 is corrupt, and run 191 is incomplete. The accepted count is therefore
not proof of 190 intact runs. Preserve all
remaining evaluation-001/002 artifacts as interrupted, incomplete engineering
evidence; do not repair, selectively replace, or analyze their prefix as the
final performance sample. Earlier analysis-amendment and supervisor-pause
history remains in [VALIDATION.md](VALIDATION.md#november-30-m5-pause-and-analysis-only-amendment).

The final [evaluation-003 plan](../results/m5-evaluation-003/plan.json) retains
the identical 630 specifications, order, 30-block sample count, constants,
and four runtime binaries. Six helpers, including the integration validator,
remain unchanged. The campaign driver now flushes raw files and atomically
publishes progress between runs, flushes the plan before first launch, and
verifies raw/helper identity on resume; 13 offline durability tests passed.
Its added inter-run I/O changes spacing and does not guarantee host/storage
durability. Final plan SHA-256:
`7c903bd4f11d38f539d4752a6dbe3e373d6e3c4a1ccc0b79649c70549695a14e`.
It [launched at 17:42:10 UTC](../results/study-004/launch.json) through detached
`study-004/driver.py`, recorded PID 4562. No prior observations are reused;
no held-out effects were inspected in choosing the restart.

Post-reboot [Linux smoke](../results/smoke/run-20261130T173257Z-ZiEcui/run/verification.json)
and [integration analysis](../results/smoke/run-20261130T173257Z-ZiEcui/integration.json)
passed. [Publication](../results/post-reboot-backend-001/publication/verification.json)
passed; the [complete clean allocation repeat](../results/post-reboot-backend-002/steps/verification.json)
passed all three trials with worst error 0.415108 percentage points. The earlier
post-reboot allocation failure remains preserved with unchanged criteria and
[diagnosis](../results/post-reboot-backend-001/steps-failure-diagnosis.json).
The [real terminal rehearsal](../results/demo/rehearsal-001/verification.json)
passed 1,500 requests, full integration and cleanup in 17.76 s; its actual cast
is not a Zoom recording. M5 completion is recorded above; M6 submission gates
remain open. See the [recovery record](VALIDATION.md#november-30-vm-reboot-and-whole-study-restart)
and [current reproduction commands](REPRODUCE.md).

## 1. Your task and first action

You are continuing an existing individual CSE 506 Operating Systems project. Work in:

~~~text
/home/vboxuser/BackpressureOS
~~~

Read this handoff, inspect the current repository and running processes, and continue the implementation promised in the November 13 progress report. The immediate objective is **coherent live weight publishing followed by measured CPU-allocation response**.

Start with milestones M0, M1, and M2 below. Complete a finite, reproducible weight-step validation before collecting pipeline performance results. At each milestone, explain what changed, what ran, where the evidence lives, and what remains unverified. Continue routine authorized implementation and validation without asking the user to approve every command.

This document describes the state checked on November 30. Recheck it before acting; another agent or the user may have made changes since then. The milestone dates below are new planning targets, not historical results.

## 2. Project purpose and scope

BackpressureOS studies whether adapting CPU scheduling preferences to measured stage computation costs and queue pressure improves a lossless pipeline when the expensive stage changes.

The workload is:

~~~text
precomputed intended arrivals -> bounded ingress queue -> A -> B -> C -> completion
                                                        bounded interstage queues
~~~

There is one worker thread per stage. Every request must complete, and latency includes waiting outside the bounded ingress queue.

The central hypothesis is about competition among runnable workers. Full queues already block producers under ordinary Linux scheduling. The custom policy must add value while multiple workers are runnable and competing for limited CPU. A quiet workload with spare CPU may show no benefit.

This is a Rust userspace workload and controller plus a C/eBPF sched_ext CPU scheduler, with a separate Rust loader. It is not a new operating system. The correction is a heuristic; no throughput-optimality, stability, fairness, or performance-improvement proof exists.

### Research questions

| Question | Intended comparison | Interpretation |
|---|---|---|
| H1: Does cost adaptation help? | Cost-only bpos versus calibrated fixed stage weights in the same bpos scheduler | Effect of adapting to measured computation costs |
| H2: Does live queue feedback help? | Full policy versus cost-only and cost plus a calibrated frozen downstream multiplier | Value of current queue information beyond cost adaptation or a fixed downstream preference |
| Scheduler mechanism control | Equal-weight bpos versus default Linux | Aggregate effect of changing the scheduler with adaptive feedback disabled |
| H3: Does the custom mechanism help? | Same controller through bpos versus per-thread Linux nice | Comparison of different scheduling mechanisms; matching numerical weights does not imply matching CPU service |
| Optional H4 | Userspace controller versus kernel-resident controller | Only investigate if overhead measurements justify it |

H1-H3 are project commitments in the research plan. The course itself requires a meaningful custom scheduler, suitable evaluation against at least one baseline, and analysis; it does not prescribe these exact hypotheses. Keep any scope deviation explicit rather than silently dropping a promised comparison.

## 3. Sources and reading order

Paths in code blocks are repository-relative unless absolute. These links work from this document in docs/.

1. [Submitted progress-report copy](../output/pdf/BackpressureOS_Progress_Report_Nov13_2026.pdf).
2. [Editable report source bundle](../output/pdf/BackpressureOS_Progress_Report_Nov13_2026_LaTeX_Source.zip). The main file inside is BackpressureOS_Progress_Report_Source/backpressureos-progress.tex.
3. [Course assignment](../output/reference/course-project.pdf), copied from the user's project (1).pdf.
4. [Validation record](VALIDATION.md) and results/nov13/custom-03/.
5. [Research contract](RESEARCH_CONTRACT.md).
6. [Existing roadmap](NEXT_STEPS.md).
7. [Kernel runbook](SCHED_EXT.md), followed by the implementation files listed below.

The report copy is the corrected November 13 report prepared in the earlier session and identified by the user as their submitted midterm report. The course calls it a progress report.

Some older README/runbook caveats predate successful kernel validation or the report corrections. In particular, do not infer from older prose that all executions receive 1 ms slices or that the epoch field already guarantees coherent publication. Use the actual source and dated evidence to resolve discrepancies.

To read the report's LaTeX without installing a PDF tool:

~~~bash
python3 - <<'PY'
import zipfile
with zipfile.ZipFile("output/pdf/BackpressureOS_Progress_Report_Nov13_2026_LaTeX_Source.zip") as z:
    print(z.read("BackpressureOS_Progress_Report_Source/backpressureos-progress.tex").decode())
PY
~~~

## 4. Environment, Git, and recent recovery

| Item | Checked or recorded value |
|---|---|
| Primary development checkout | /home/vboxuser/BackpressureOS inside Ubuntu |
| Mac checkout | /Users/hitanshpaliwal/Uni/Academics/CSE_509_OS/Project/BackpressureOS |
| SSH from the Mac | ssh -p 2222 vboxuser@127.0.0.1 |
| VM name | Ubuntu-26.04.1 |
| Guest | Ubuntu 26.04.1, ARM64, six vCPUs |
| Running kernel, checked Nov 30 | 7.0.0-43-generic |
| Matching Ubuntu kernel-source package | 7.0.0-43.43 |
| Source symlink, checked Nov 30 | /home/vboxuser/linux -> /home/vboxuser/linux-7.0.0-43.43 |
| Rust/Cargo, checked Nov 30 | 1.100.0 |
| Clang/LLD in the Nov 13 validation | 21.1.8 |
| bpftool in the Nov 13 validation | 7.7.0 |
| Loader dependency | libbpf-rs pinned to 0.27.2 |
| Git remote | git@github.com:hpaliwal8/BackpressureOS.git (private) |
| Branch at handoff | main |
| Code HEAD on both machines | b2959cd4d259e34100b11a8f9c073e4a39df93d2 |
| Milestone tag | nov13-milestone |
| Scheduler at handoff check | disabled; no running bpos/Cargo process found |

The workspace directory contains CSE_509_OS, but the assignment and report say **CSE 506**. Use CSE 506 on deliverables.

On November 30, VirtualBox failed to resume a saved session with VERR_SSM_LOAD_CONFIG_MISMATCH for virtio-scsi. The full VM directory was preserved with an APFS clone and matching file-size inventory before the failed saved state was discarded and the guest cold-booted. SSH now works with the Mac's public key. Nine workspace tests and the release userspace build passed after recovery. The BPF attachment experiment was not rerun during that restart session.

Host-side recovery copies:

~~~text
/Users/hitanshpaliwal/VirtualBox VMs/BackpressureOS-pre-restart-20261130
/Users/hitanshpaliwal/VirtualBox VMs/BackpressureOS-pre-git-recovery-20261113T165915Z
~~~

The older powered-off checkpoint is pre-nov13-kernel-validation, UUID 0be71695-a260-4414-9b50-e95ad87b511c. Restoring it would rewind later filesystem work; do not restore it casually.

The handoff and report copies are local additions, not GitHub-published artifacts. At creation, the Ubuntu tracked worktree was clean and the Mac had an untracked output/ directory. No code implementation has occurred beyond b2959cd in this session. Inspect current status before modifying or syncing anything.

Use the Ubuntu checkout for code changes and execution. The Mac folder is a separate copy. Do not overwrite one with the other or reset a dirty checkout. The private remote already exists; no repository recreation or credential setup is needed. Keep changes local unless the user explicitly authorizes a push or PR. Do not place passwords, private keys, or tokens in documentation, scripts, logs, or Git.

## 5. Architecture and file map

| Component | File | Responsibility |
|---|---|---|
| Workload | crates/bpos-benchmark/src/main.rs | Three FIFO stages, bounded queues, synthetic CPU work, intended arrivals, worker enrollment, completion CSV |
| IPC | crates/bpos-ipc/src/lib.rs | Shared-memory layout, atomic snapshots, Linux clocks, affinity, BPF-map syscalls, SCHED_EXT enrollment |
| Policy | crates/bpos-policy/src/lib.rs | Measured cost estimates, queue correction, smoothing, integer weight quantization |
| Controller | crates/bpos-controller/src/main.rs | Periodic telemetry reads, optional map publishing, CSV and overhead logging |
| BPF scheduler | bpf/scx_bpos.bpf.c | Custom virtual-time DSQ, task/weight lookups, callbacks and runtime charging |
| C ABI | bpf/bpos_wire.h | Map value layouts mirrored in Rust |
| Loader | crates/bpos-loader/src/main.rs | Load object, initialize and pin maps, attach struct_ops, print counters, detach |
| Kernel build | scripts/build-bpf.sh | Build the project BPF code against the matching Linux tools/sched_ext tree |
| Preflight | scripts/check-kernel.sh | Kernel, BTF, sched_ext, bpffs, and tool checks |
| Finite callback check | scripts/milestone.py | Baseline/custom workload, logs, receipt, and cleanup |
| Status display | scripts/milestone-status.sh | Show live state and captured evidence |
| Userspace smoke | scripts/smoke.sh | Benchmark plus dry-run controller; no adaptive kernel execution |
| Trace analyzer | scripts/analyze.py | Completion/ID checks, latency, full-trace area and transition-window area |
| Update profiler | scripts/profile.py | Summarize controller CSV update durations and tick rate |

Cargo.toml contains four dependency-free userspace crates. The libbpf-rs loader is a separate Cargo project excluded from the workspace, so cargo build --workspace does not build it. Use make loader explicitly.

### Workload details

- Cost cohorts cycle through [2,3,4], [4,2,3], and [3,4,2] nominal milliseconds for A/B/C. Each has total nominal work 9 ms.
- Requests retain the cost vector assigned at intended arrival, even when earlier cohorts remain in the pipeline.
- The expensive stage moves with the cohorts. A stage sees a new cohort later than the generator's arrival transition.
- Intended arrival timestamps and request IDs are precomputed independently of completions. The actual producer can block on ingress, but the scheduled arrivals must remain unchanged.
- Each invocation currently recalibrates CPU-loop iterations independently. Equal nominal milliseconds therefore do not establish equal work between conditions.
- Workers use thread CPU time around the computation loop and publish the sample before a potentially blocking downstream push.
- A held indicator is one while a stage holds a request, including time blocked on downstream output. It does not mean the worker is currently runnable.
- The generator's incremental offered counter can lag the intended arrival schedule when blocked. Derive the primary unfinished-request metric from scheduled arrivals and completion timestamps, not just that live counter.

### Policy mathematics

For stages i = 0, 1, 2; queue capacity K; queued count q[i]; held indicator h[i]; and measured mean computation cost c_hat[i]:

~~~text
x[i]          = clamp((q[i] + h[i]) / (K + 1), 0, 1)
x[3]          = 0
correction[i] = clamp(1 + x[i] - x[i+1], 0.5, 2)
score[i]      = c_hat[i] * correction[i]
target[i]     = 0.05 + 0.85 * score[i] / sum(score)
~~~

The controller defaults to a 20 ms interval. Costs and weights have separate 100 ms exponential smoothing time constants, using actual elapsed time. Largest-remainder quantization makes integer weights sum to 3000. Equal weights are [1000,1000,1000].

Cost, frozen, and full modes learn each stage during cold start and keep output equal until every stage supplies a usable post-reset cost sample. Static and equal modes qualify after one new completion per stage. An equal fault fallback preserves learned costs and sets the starting weight and clock for recovery.

Existing modes:

| Mode | Actual meaning |
|---|---|
| equal | Equal weights |
| cost | Adaptive measured cost, no queue multiplier |
| frozen | Adaptive measured cost multiplied by fixed stage biases; default [1,1,1.5] |
| full | Adaptive cost plus live queue correction |

**Frozen is not a fixed-weight baseline.** A separate static-weight mode still needs implementation. The default frozen multiplier is not a calibrated control.

### Kernel and publication details

- Scheduler name: bpos.
- Only explicitly enrolled SCHED_EXT threads use it, via SCX_OPS_SWITCH_PARTIAL.
- A TID-to-stage map identifies workers. Register the kernel TID, not just the process ID.
- Custom enqueue inserts into a shared virtual-time DSQ with a 1 ms slice; dispatch moves tasks to a CPU-local queue.
- There is no custom select_cpu callback. The default idle-CPU path can bypass custom enqueue and its slice assignment.
- running stores a timestamp and effective weight. stopping charges elapsed time inversely to that saved weight.
- Map publications with zero/future/older-than-250-ms timestamps, missing lookups, or an invalid selected weight fall back to equal weight. The selected weight must be between 150 and 2700.
- The loader initializes equal weights with timestamp zero. The November 13 demo exercised equal-weight fallback.
- stage_weights is currently a one-entry BPF array map with a 24-byte value: epoch (u32), three weights (u32 each), updated_mono_ns (u64).
- An epoch field by itself is not a validated multi-field synchronization protocol. No coherent publication mechanism has been implemented or live-verified.
- The controller records sample ages but writes a fresh current-time publication timestamp each tick. Publication freshness does not prove observation freshness.
- The controller's --publish flag is opt-in. Without it, outputs are dry-run calculations.
- Partial switching and competing fair-class work can change service availability. Keep controller/generator placement controlled and measure service rather than interpreting weights as CPU reservations.

Runtime paths:

~~~text
/dev/shm/backpressureos_telemetry
/sys/fs/bpf/bpos_stage_weights
/sys/fs/bpf/bpos_stage_tids
/sys/kernel/sched_ext/state
/sys/kernel/sched_ext/root/ops
~~~

Keep C/Rust ABI layouts consistent when changing a map value or telemetry format. Rebuild the BPF object and loader, detach old instances, and handle existing pins deliberately. Do not remove pins belonging to a live or unrelated experiment.

## 6. What has actually been verified

The immutable November 13 evidence is under results/nov13/. The main custom run is custom-03.

| Check | Recorded result |
|---|---|
| Workspace release build and tests | Passed; 7 policy tests and 2 IPC/ABI tests |
| Userspace dry run | 75/75 requests completed with telemetry/weight CSV output |
| Stock scx_simple | Attached, counters increased, exited cleanly |
| Custom BPF and loader | Built, passed verifier, attached |
| Live state | enabled, ops=bpos |
| Worker enrollment | Three real TIDs under SCHED_EXT |
| Custom-03 completion | 75/75 |
| Custom-03 counters | 12 enqueue and 233 running callbacks |
| Custom trace | Five enqueue debug messages captured |
| Cleanup | Loader exit 0, scheduler disabled, no project pins |
| Earlier custom-02 run | 75 completions, 22 enqueue and 223 running callbacks, clean detach |
| Nov 30 restart check | Nine workspace tests and userspace release build passed again |

Evidence files:

~~~text
results/nov13/verification.json
results/nov13/custom-03/verification.json
results/nov13/custom-03/live.json
results/nov13/custom-03/baseline.log
results/nov13/custom-03/benchmark.log
results/nov13/custom-03/loader.log
results/nov13/custom-03/trace.log
results/nov13/custom-03/baseline_requests.csv
results/nov13/custom-03/custom_requests.csv
results/nov13/milestone-live.png
~~~

The finite callback workload used 75 requests, 25 per phase, 90 requests/s, queue capacity 8, workers on CPUs 1-2, generator on CPU 0, and a 1200 ms start delay.

Important limits:

- Peak unfinished requests were 2 for the baseline and 3 for bpos, below capacity 8. Neither run filled a queue.
- Nominal demand was 0.81 CPU-seconds per second across two worker CPUs. Sustained contention was not established.
- Independent calibration rates were 0.3628 and 0.4642 iterations/CPU-ns, so actual loop counts differed.
- The recorded timing values are not a controlled performance comparison.
- Callback counts do not identify every dispatch path or establish correct weighted allocation.
- No verified adaptive scheduling benefit, weight-step CPU-share response, telemetry-heartbeat protocol, calibrated static comparison, nice adapter, or repeated performance experiment exists yet.
- Nine passing tests cover limited policy/ABI behavior. They do not prove controller stability, kernel update coherence, or live service allocation.

Preserve these records. Put new runs in new directories.

## 7. Corrections already made to the submitted report

Do not reintroduce these six logical errors in implementation notes or the final report:

1. Transition-window unfinished area differs from full-trace total latency. Clip every request's contribution to the chosen window.
2. Ordinary blocking already stops full-queue producers. Explain the benefit sought among competing runnable stages.
3. The callback demo did not fill queues. Obtain measured queue buildup and contention before testing the backpressure hypothesis.
4. A custom enqueue slice of 1 ms does not mean every execution gets that slice. Instrument the paths actually used.
5. A fresh map timestamp can carry old observations. Implement and test measurement freshness separately.
6. Use explicit causal comparisons with independently calibrated controls. Do not treat beating an arbitrary downstream preference as evidence for live feedback.

### Primary metric to implement and preserve

For intended arrival a[j], completion d[j], arrival-phase transition t[k], and W = 1.5 seconds:

~~~text
A[k] = sum_j max(0, min(d[j], t[k] + W) - max(a[j], t[k]))
~~~

This is the integral of all unfinished offered requests over [t[k], t[k]+W]. It includes ingress waiting and overlapping lifetime from requests already in flight at the transition.

Use identical relative windows across paired conditions. Space evaluation transitions at least 1.5 s apart, preferably with enough room to observe response and steady behavior. Record stage-local cohort transitions as diagnostics; do not silently change the primary window origin to a completion or stage-observation time.

Separately:

~~~text
Full drained-trace area = sum_j (d[j] - a[j])
~~~

The analyzer already checks this full-trace identity. A later review checked its window integration against direct clipping for 200 windows across the two saved traces. Add durable regression coverage when extending the analyzer, including carry-in, carry-out, exact boundaries, missing IDs, and incomplete runs.

Use request*ms for reported area, with consistent timestamp conversion. Lower is better. Analyze whole-run paired differences across repetitions; requests within one run are not independent experimental replicates. Record timed-out and incomplete runs explicitly rather than discarding them or reporting completed-only latency as if the run drained.

## 8. Existing commands and first preflight

Run these from an Ubuntu Remote SSH terminal. The current Rust crates use Linux interfaces; the Mac is not the runtime target.

~~~bash
cd /home/vboxuser/BackpressureOS
pwd
git status --short --branch
git log -3 --oneline
uname -a
nproc
rustc --version
cargo --version
bash scripts/check-kernel.sh
~~~

Inspect existing bpos processes, scheduler state, and pinned maps before starting another run. Preserve any work that is already active.

~~~bash
cargo test --workspace
cargo build --release --workspace
export LINUX_TREE=/home/vboxuser/linux
make bpf
make loader
~~~

The userspace build and tests were rerun on November 30. The next BPF work still needs a current BPF build and attach check.

The existing callback runner can create a fresh baseline receipt:

~~~bash
sudo python3 scripts/milestone.py \
  --output results/dev-restart-baseline-001 \
  --hold-seconds 0
~~~

Choose another unique directory if that path already exists. The runner requires CPUs 0, 1, and 2, checks for an existing scheduler/pins, and captures cleanup. Its workload remains the underloaded callback check; it does not perform the weight-step or adaptive experiment.

Current userspace smoke testing uses `make smoke` to invoke `scripts/smoke.sh`,
which creates a unique output directory and fixed-work manifest, then runs the
finite unprivileged Linux condition. The original handoff's fixed-output smoke
has been replaced. See [REPRODUCE.md](REPRODUCE.md) for all build prerequisites;
do not run smoke during the frozen evaluation. Archived evidence remains intact.

The loader's manual invocation is:

~~~bash
sudo ./crates/bpos-loader/target/release/bpos-loader bpf/build/scx_bpos.bpf.o
~~~

Stop the loader normally with SIGINT and verify detached state and pin cleanup. Finite validation scripts should implement cleanup on both success and failure. The current loader's normal exit path works; do not assume every error path is already cleanup-safe.

Kernel builds require the matching Linux tree. Earlier fixes that should be retained:

- Correct Cargo workspace placement of exclude/default-members.
- Linux 7.0 task-vtime setter compatibility.
- One checked READ_ONCE stage index, avoiding a verifier-rejected reread.
- Canonical source-tree paths and installed bpftool in the BPF build script.
- Visible libbpf warnings; BPOS_LIBBPF_DEBUG=1 enables additional diagnostics.

Consult the actual guest sources before making kernel API changes. Do not perform an unrelated toolchain/kernel upgrade during experimental setup.

## 9. Milestones derived from the submitted report

These dates replace the earlier November 22 planning targets. Today is November 30; the course deadline remains December 11. Dates are targets, while completion gates determine whether measurements are interpretable.

| Milestone | Target | Report basis | Deliverable |
|---|---|---|---|
| M0: Reestablish the development baseline | Nov 30 | Sections 3-4 | Current environment/build receipt and clean baseline run |
| M1: Coherent live weight publication | Dec 1 | Sections 5-6 | Validated update/read protocol and publication-expiry checks |
| M2: Demonstrate CPU-allocation response | Dec 2 | Section 6 | Repeated single-CPU weight-step evidence |
| M3: Comparable workloads and trustworthy observations | Dec 3-4 | Sections 4-6 | Fixed-work replay, measurement freshness, runnable/queue diagnostics |
| M4: Complete controller integration and comparison modes | Dec 5 | Section 6 | Live pipeline, calibrated static/frozen controls, nice adapter |
| M5: Controlled evaluation and analysis | Dec 6-8 | Section 6 | Paired runs, uncertainty, overhead, reproducible figures/tables |
| M6: Final report and working demo | Dec 9-10 | Section 6 and assignment | <=5-page PDF, <=5-minute Zoom demo, reproducible implementation |
| Submission buffer | Dec 11 | Course deadline | User review and submission |

M3 workload/instrumentation work can proceed while M1-M2 are being debugged, but M5 performance claims depend on all earlier correctness and measurement gates.

### M0: Reestablish the development baseline

Build:
- Confirm the current VM, worktree, kernel source, compiler versions, affinity availability, and active scheduler.
- Preserve dirty files and use a focused development branch if appropriate.
- Run relevant builds/tests and a fresh finite callback check after confirming the VM is idle.

Done when:
- Current build/test results and the source revision are recorded.
- The finite workload completes and cleanup restores disabled state without stale project pins.
- Existing November 13 artifacts remain unchanged.

Artifacts: a new run directory containing commands, environment metadata, logs, and a verification receipt.

### M1: Coherent live weight publication

Build:
- Choose and document a mechanism that provides a coherent tuple of epoch, weights, and timestamp under concurrent userspace updates and BPF reads.
- Validate the mechanism against this kernel and libbpf version. A monotonically increasing epoch alone is insufficient.
- Add inspection/diagnostics for published values and values consumed by the scheduler; userspace logs alone cannot establish kernel consumption.
- Preserve checked indices, valid weight bounds, and the publication-expiry fallback.
- Keep C and Rust layouts aligned and make map recreation/cleanup deliberate when changing schema.

Done when:
- Unequal valid vectors are observed by the kernel while workers execute.
- Alternating distinct vectors under stress produces no observed mixed tuple, with a documented synchronization argument in addition to the stress test.
- Invalid/missing/stale publication paths demonstrably use equal weight. Expiry is evaluated when the scheduler reads the map; do not promise a timer-driven update when no callback runs.
- The test records publication/read timing, exits cleanly, and is repeatable.

Artifacts: protocol notes, appropriate ABI/concurrency tests, update/read logs, and a finite live verification script.

### M2: Demonstrate CPU-allocation response

Build:
- A small harness with three independent CPU-bound workers registered as stages A/B/C. Do not use the blocking pipeline for this first mechanism test.
- Pin all three workers to one available guest CPU. Place the publisher and monitoring process on another CPU.
- Run equal weights, favor A, favor B, and restore equal weights, for example:

~~~text
[1000,1000,1000] -> [1500,750,750] -> [750,1500,750] -> [1000,1000,1000]
~~~

- Measure per-thread CPU time, not completed loop counts as a proxy for CPU service.
- Capture intended/published/effective weights, epochs, actual run durations, and dispatch-path evidence.
- Stop publishing and separately verify the >250 ms expiry fallback.

Done when:
- Measured allocation responds reproducibly in the intended direction when the favored worker changes.
- Compare settled shares against the expected normalized weights under this controlled setup. Prespecify the measurement interval, settling exclusion, and tolerance; investigate failures rather than loosening tolerance after seeing results.
- Suggested initial protocol: three repetitions, five seconds per phase, omit the first second of each phase, and initially inspect errors against a five-percentage-point tolerance. These are proposed test settings, not measured guarantees.
- All workers remain runnable during sampled phases, the scheduler stays attached, and cleanup succeeds.

Artifacts: raw CPU-time samples, effective-weight trace, a time-series plot, summary of every repetition, and a pass/fail receipt. Do not begin the full policy comparison campaign if allocation control is not established.

### M3: Comparable workloads and trustworthy observations

Build:
- Replace per-invocation calibration in compared conditions with fixed operation counts or a saved calibration/workload manifest reused by all conditions.
- Preserve identical intended arrival schedules and per-request cost cohorts. Record hashes of the generated workload manifest.
- Add longer phases compatible with the 1.5 s metric window.
- Record queue occupancy, blocked/runnable state, per-thread CPU service, runnable delay, stage-local cohort transitions, observation age, and control/application lag.
- Add a telemetry heartbeat or equivalent validity mechanism. Retain cost estimates when fresh telemetry confirms idleness; fall back to equal weights when telemetry becomes unavailable/expired.
- Distinguish an old computation sample caused by normal idleness or output blocking from a failed observation source. A heartbeat must attest to observation health, not merely to a timer thread still running.
- Validate the shared-memory snapshot ordering and any ABI changes on ARM64.
- Preserve evidence for aborted/incomplete runs, including scheduled arrivals.

Done when:
- Paired modes consume the same request/work manifest.
- A diagnostic pilot demonstrates actual runnable competition and queue buildup, while a quiet control remains available.
- Pausing/killing the observation source while publication continues cannot leave stale observations represented as healthy.
- Startup, normal idle periods, blocked workers, source restart, terminal completion, and controller restart have defined and tested behavior.
- The clipped metric and full-drain identity agree with independent calculations; missing/incomplete requests are reported.

Artifacts: workload manifest, replay support, expanded telemetry schema, fault-injection receipts, and a pilot report identifying valid workload regimes.

### M4: Complete controller integration and comparison modes

Build:
- Run benchmark -> telemetry -> controller -> BPF publication -> effective scheduling -> measurement as one finite workflow.
- Add a true fixed-weight mode for the calibrated static baseline.
- Retain equal, cost, frozen, and full modes; calibrate static weights and frozen multipliers on separate workloads before evaluation.
- Implement the Linux nice adapter using the same policy outputs and update cadence. Apply it to worker TIDs and record requested versus actual nice values.
- Document discrete nice conversion, privilege requirements for raising priority, and the fact that matching weights does not equate the scheduler internals.
- Match or separately measure controller, publisher, telemetry, and instrumentation overhead across conditions.

Done when:
- Every comparison condition can run from the same manifest and finish with cleanup.
- Live policy changes are linked to observed service changes in the pipeline.
- The static mode holds weights fixed; frozen mode keeps its multiplier fixed while still adapting cost.
- Each backend records its actual configuration and effective controls.
- Control tuning is frozen before held-out trials.

Artifacts: mode/adapter implementation, matched experiment configurations, calibration receipts, and finite integration checks.

### M5: Controlled evaluation and analysis

Build/run:
- Use a small, justified matrix spanning quiet, contended, and queue-building conditions, with equal nominal total work and moving cost cohorts.
- Preserve workload identity, affinity, CPU budget, phase timing, and instrumentation across each comparison.
- Randomize paired condition order; use whole runs as repetitions. Choose repetition counts from a diagnostic pilot before held-out evaluation.
- Evaluate H1, H2, the equal-weight mechanism control, and H3 separately.
- Measure map update latency, controller CPU use, telemetry/observer cost, scheduler overhead, and whole-workload impact. The existing profile.py only covers part of this.
- Preserve negative results, failures, timeouts, and inconclusive comparisons.

Done when:
- Every figure/table can be regenerated from saved raw data and commands.
- Report the paired effect and confidence interval for 1.5 s unfinished-request area, with latency distributions and throughput as secondary outcomes.
- Explain observed behavior using CPU service, runnable delay, queue evolution, cohort arrival, and control lag.
- If the policy does not help, the analysis explains the evidence without changing workloads or exclusions to manufacture a benefit.
- VM results are described as VM results; host scheduling and interference remain limitations.

Artifacts: run manifests, raw request/telemetry/weight traces, paired analysis, overhead measurements, and final-ready figures with units and sample sizes.

### M6: Final report and working demo

Prepare:
- A LaTeX PDF using the official USENIX template and OSDI '27 formatting: two columns, 10-point, US Letter.
- At most five pages including figures, tables, and references; include Hitansh Paliwal's name.
- Cover motivation, contributions, background, implementation, evaluation, tradeoffs, limitations, conclusion, and sources.
- A Zoom recording of at most five minutes showing the algorithm, workload, and an actual running scheduler demonstration.
- Include the accessible Zoom link in the final report and check instructor access.
- Provide implementation access and build/run commands sufficient to reproduce key results. The repository is private, so do not assume its URL alone grants instructor access.
- Attribute the inherited scx_simple virtual-time queue, distinguish project modifications, and acknowledge AI assistance consistently with the course requirements. The student must understand, independently verify, and review the deliverables.

Done when:
- The final PDF is rendered and visually checked within the five-page limit.
- The demo genuinely runs the intended scheduler and workload.
- Key results reproduce from documented commands, and source/evidence revisions are recorded.
- The user has reviewed the technical claims, demo, sharing arrangement, and submission materials.

Optional H4 is outside the required implementation sequence. Do it only if measured userspace overhead justifies the work and the required evaluation/deliverables are already secure.

## 10. Evidence and workflow conventions

For each new milestone or experiment, use a new directory such as results/weight-step/<run-id>/ or results/evaluation/<run-id>/. These are proposed new paths, not existing completed results.

Record:
- Source commit and dirty diff/source hash, so uncommitted development runs are identifiable.
- Kernel, architecture, tool versions, CPU topology/affinity, and relevant VM conditions.
- Exact commands, mode, calibrated constants, workload hash, timestamps, and randomization seed/order.
- Intended arrivals, completions, per-stage observations, published/effective weights, CPU service, and overhead.
- Exit codes, failures, timeouts, scheduler state before/after, and remaining pins.
- Analysis configuration, exclusions decided before evaluation, and output figure/table paths.

Check .gitignore when archiving results: root results/*.csv and results/*.json, build outputs, and target directories are ignored. Preserve raw evidence deliberately without committing generated binaries or secrets.

Update docs/VALIDATION.md with a dated new section after a successful milestone, preserving the November 13 record. Update docs/NEXT_STEPS.md as tasks become verified. Keep proposed, implemented, and runtime-validated status distinct.

Use meaningful tests for new behavior: publication consistency, invalid/stale inputs, restart behavior, fixed trace identity, metric boundaries, and integration cleanup. Existing policy tests mainly cover basic invariants; they are not a substitute for the live allocation test.

If the deadline becomes tight, finish correctness and a small interpretable evaluation first. Preserve H1-H3 as explicit commitments; any omission belongs in the final limitations and user discussion. Defer optional kernel-resident control.

## 11. Instructions to the receiving agent

1. Confirm the remote working directory, current branch/diff, and live scheduler/process state.
2. Read the report and evidence paths above. Do not repeat claims of adaptive benefit from callback counts.
3. Summarize any differences between this handoff and the current code.
4. Implement M1 and the M2 harness after completing the needed M0 checks.
5. Run bounded VM experiments with cleanup and preserve evidence.
6. Report the measured weight-to-service result and the next blocking issue before moving into performance evaluation.
7. Work through M3-M6 using their completion gates, keeping the user informed with concise updates.
8. Keep GitHub publishing, instructor sharing, and submission actions subject to explicit user authorization.

The next useful result is a reproducible trace showing that the favored worker's measured CPU allocation changes when its published weight changes.

