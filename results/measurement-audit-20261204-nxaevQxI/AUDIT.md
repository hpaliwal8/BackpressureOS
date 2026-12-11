# Evaluation measurement audit

December 4, 2026. The application backlog, per-request latency, completed throughput, and paired comparison calculations reproduced from raw journals. The CPU step response also reproduced across two measurement sources. Four instrumentation and validation issues remain. The available performance evidence leaves the benefit of the adaptive policy unresolved.

## Application outcomes

The primary outcome counts time spent by every scheduled, unfinished request in five 1.5-second windows. Waiting before admission to a bounded queue contributes. The recorded endpoint is the end of stage C computation, before writing the completion to disk. The elapsed interval for throughput runs from the first scheduled arrival to the last recorded completion. [Measurement definitions](../../docs/TELEMETRY.md)

An independent implementation integrated the cumulative offer and completion counts using sorted timestamps and integer prefix sums. It matched each of the **3,150** archived window areas exactly. All **1,152,900** requests had unique completions and the scheduled work and arrival offsets matched the frozen design. All 90 block/regime manifests matched across the seven modes. Each run's mean, p95, p99, elapsed time, and completed throughput also matched. [Offline verification](campaign-verification.json) · [Independent calculation](audit_campaign.py)

The current verifier accepts **629 of 630** runs. The raw controls independently show a 312.204 ms observation at actuation in `b25-quiet-frozen`, exceeding the 250 ms limit. This withholds the quiet full-versus-frozen comparison. All **14** eligible absolute and relative estimates reproduced, including their unadjusted 95% intervals from 20,000 paired whole-block resamples. Each interval includes zero. For example, under contended load the mean paired percentage change for full versus cost-only was **+5.0%** in backlog area, with an interval of **−8.1% to +19.5%**. Lower backlog is better. The original experiment used one VM and capped replication at 30 blocks. [Comparison results](campaign-verification.json) · [Frozen protocol](../../docs/EVALUATION_PROTOCOL.md)

**Live positive control.** Two ordinary-Linux runs replayed the same 120 jobs using the current release benchmark. An external process stopped one run across its cohort boundary for 399.6 ms. Fifteen scheduled arrivals during the pause alone required at least 2,927.9 request·ms of transition area. The measured area was 3,633.8 request·ms, versus 154.8 in the matched baseline. P95 latency rose from 5.46 to 256.34 ms. Both runs drained. This experiment tested measurement sensitivity. [Live verification](live/verification.json) · [Signal timestamps](live/paused/intervention.json) · [Raw journals](live/)

## CPU allocation and observed load

Across three archived weight-step trials and 12 settled four-second windows, reported per-stage thread CPU shares were within **0.42 percentage points** of their targets. Independently clipping kernel run intervals to the same windows gave shares within **0.04 percentage points** of the reported CPU shares. Even allowing any monotone CPU-counter path between neighboring readings, the largest possible deviation from target was 0.62 points. [CPU checks and raw-input hashes](diagnostic-verification.json)

| Offered load | Usable runs | Runs with any queue sampled full | Median fraction of time with 2+ workers sampled runnable | Median completed requests/s |
| --- | ---: | ---: | ---: | ---: |
| Quiet, 40/s | 209 | 2 | 27.9% | 40.03 |
| Contended, 105/s | 210 | 39 | 68.0% | 105.01 |
| Queue building, 160/s | 210 | 210 | 97.2% | 131.04 |

The queue durations and runnable fractions reproduced when holding the last sample until the next observation. These are estimates between samples. One gap intersecting the workload lasted 433 ms. Quiet describes an offered rate, and two accepted quiet runs filled a queue. Throughput at the two lower rates tracked the offered input and gives little information about spare capacity. [Raw observer cross-check](observer-verification.json)

## Findings

| Measurement | Evidence and remedy |
| --- | --- |
| Frozen workload validation | A generated two-block, seven-mode fixture supplied one transition per run. The campaign gate accepted all 14 runs when the frozen configuration specified six cohorts, and also accepted a separate fixture declaring four times the actual rate. Check each manifest against the configured work, rate, cohort count and boundaries, and verify the number and placement of primary windows. The 630 archived workloads passed these independent design checks. [Campaign gate](../../scripts/analyze_campaign.py#L446) |
| Controller tick timing | In both recent Linux and static-BPF runs, all 446 healthy updates assigned `update_begin_ns` to the tick timestamp. The reported tick-to-backend interval was consequently zero throughout. Preserve the original tick time and a distinct actuation time, and use the actuation time for freshness checks. [Controller](../../crates/bpos-controller/src/main.rs#L675) · [Diagnostic calculation](../../scripts/summarize_diagnostics.py#L163) |
| Single-CPU accounting gate | Doubling only the CPU counters in a saved step fixture preserved relative shares. The gate accepted all four settled windows at approximately 200% utilization on one pinned CPU. Check summed CPU service against elapsed single-CPU capacity with an allowance for endpoint sampling uncertainty. The real recorded windows used 99.99–100.00% of that CPU, rounded. [CPU validation](../../scripts/analyze_weight_step.py#L193) |
| BPF publication delay | Of 2,706 epochs with a captured kernel read in the three event-enabled overhead trials, nine first-read timestamps preceded userspace backend return. That return includes map readback. The export calls those reads “during syscall” and switches the lag origin to backend start for just those rows. The raw intervals establish bounds on the visibility-to-read delay. Record publication call boundaries separately from readback and report delay bounds using the kernel read interval. [Overhead export](../../scripts/analyze_overhead.py#L169) · [Backend](../../crates/bpos-controller/src/main.rs#L377) |

The 630-run dataset measures the archived binaries. A new performance claim for the revised scheduler or controller needs a fresh frozen evaluation. The timing issues can be checked first with targeted instrumented runs. The overhead trials isolate selected component costs and the effect of enabling kernel event logging. The whole-system cost of instrumentation remains open. [Overhead design](../../docs/EVALUATION_PROTOCOL.md#L124) · [Diagnostic evidence](diagnostic-verification.json)

## Reproduction

The source checkout was `dev/coherent-weight-publication` at `3635739f25550e5d57bf311acc8a4e2597683eba` with the existing review fixes in the working tree. The compressed reference is the previously saved current-verifier reanalysis. Its uncompressed SHA-256 matches the recorded receipt, and the check verifies the analyzer source hashes. All new live journals and signal observations are under `live/`. The project suite passed 25 Rust tests and 151 Python tests. [Reference receipt](../review-regressions-20261204-rLURLk1v/archived-evaluation-recheck.json) · [Test log](tests.log)

From the project root, use an empty output directory and the recorded build for the binary identity checks.

```bash
audit=results/measurement-audit-20261204-nxaevQxI
dest=$(mktemp -d)
python3 "$audit/audit_campaign.py" "$dest/campaign.json"
python3 "$audit/audit_observer.py" "$dest/observer.json"
python3 "$audit/audit_diagnostics.py" "$dest/diagnostics.json"
cargo build --locked --release -p bpos-benchmark
python3 "$audit/measure_pause.py" "$dest/live"
```
