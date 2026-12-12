# Solo dispatch and evaluation gate verification

On the ARM64 Linux guest, a single busy BP-OS worker recorded **one involuntary switch in 814 ms** on the final build. The original audit measured **399 in 775 ms** on the same manifest. Linux recorded two in 811 ms in the new control. Both final workers recorded zero voluntary switches in the sampled window. The kernel event ring was disabled. A separate sampler read the task's OS counters and the pipeline observer confirmed that B and C slept throughout the window. [Final counts and input hashes](final/switch-result.json) · [Original counts](../allocation-audit-20261211-D8Zy2cDZ/switch-result.json)

## What the scheduler did

On the single worker CPU, an empty shared queue now renews the running worker's 1 ms grant in place. Each renewal closes the previous charge and rereads the publication at the same execution-counter boundary. In the diagnostic solo trial, A received all measured worker CPU. Across its two live-weight windows, it consumed 394 publication changes at in-place renewals. The first expired read occurred 251.83 ms after the single publication, using the equal fallback. Once B woke, A and B received 20.01% and 79.99% of worker CPU. Every settled phase met its previously recorded gate. [Solo protocol](final/solo/protocol.json) · [Measurements](final/solo/trial-01/analysis.json) · [Raw execution trace](final/solo/trial-01/kernel.csv)

The first 105 requests/s diagnostic exposed 47,917 ns missing between a blocking stop and stage C's next run. On this kernel a blocking dequeue invokes the stopping callback early, and a later switch can still increase the worker's execution counter. The final scheduler charges that increment when the worker resumes, with the weight held before it blocked. The diagnostic records the wakeup virtual time before the charge. Coverage extends from the first enrolled interval to the last recorded stop. In the final solo trial the verifier replayed a 1,417 ns late charge. [First diagnostic and failed check](full-105/integration.json) · [Matching kernel callback order](kernel-callbacks.txt) · [Final solo charge](final/solo/trial-01/analysis.json)

## What the evaluation gates caught

The 105 requests/s replay on the final build completed all 1,890 requests. The verifier checked 11,995 kernel intervals against the virtual-time update and bracketed 2,864 independent per-worker CPU observations. All three workers had continuous accounted service, with zero out-of-bounds observations, lost events or storage failures. This individual trial used the diagnostic ring. [Pipeline receipt](final/full-105/verification.json) · [Independent checks](final/full-105/integration.json)

A separate 14,400-request workload exercised frequent blocking at 720 short jobs per second. All requests completed. The scheduler recovered 19 post-block CPU increments totaling 178,291 ns. The verifier checked 29,393 kernel intervals and 3,086 independent per-worker observations. All passed. [Workload design](final/short-jobs.json) · [Pipeline receipt](final/blocking-stress/verification.json) · [Accounting checks](final/blocking-stress/integration.json)

All six genuine traces used by the preceding audit passed the revised CPU gate across 13,849 worker observations. In a temporary copy of the original 105 requests/s trace, stage C's 3,902 events were changed to record zero CPU. All 959 bracketed reads for C disagreed. Both the charge check and the overall integration check rejected it. [Fault injection and genuine replays](final/recheck.json) · [Reproduction](recheck.py)

The genuine December calibration and its original pilot and held-out plan have matching binaries. The same selection was rejected against this build during pilot and evaluation preparation, before a plan directory was created. The independent design check and driver preflight also rejected plans that combined different builds. No calibration probe launched a workload. [Hashes and gate outcomes](final/recheck.json)

## Repetitions and reproducibility

The publication suite passed with 25,949 publications and zero event drops. All three weight-step trials passed. In the first competition series, trials one and three passed. In trial two the counter samples bracketing a measurement endpoint were up to 54.9 ms apart, above the frozen 40 ms limit. The original failed receipt remains part of the evidence. A complete three-trial repetition passed with the same thresholds. Its largest absolute CPU-share error against target was 0.042 percentage points rounded up. All runners detached cleanly. [Publication](final/publication/verification.json) · [Steps](final/steps/verification.json) · [Missed sampling gate](final/competition/trial-02/analysis.json) · [Competition repeat](final/competition-repeat/verification.json)

The workspace passed 34 Rust and 188 Python tests, formatting and Clippy checks. The standalone loader also built and passed Clippy. The final executables and BPF object are archived with the raw hashes used by each runner. The evidence directory retains the initial build's diagnostics alongside the `final` directory. [Rust tests](final/rust-tests.log) · [Python tests](final/python-tests.log) · [Frozen binaries](final/build-artifacts.tar.gz) · [Recomputed checks](final/checks.json)

From the repository root, these commands print the archived fault checks, switch counts and independent trial replays.

```bash
python3 results/solo-dispatch-fixes-20261211-ovGmoP60/recheck.py
python3 results/solo-dispatch-fixes-20261211-ovGmoP60/final/solo-switches.py
python3 results/solo-dispatch-fixes-20261211-ovGmoP60/verify.py
```

## Scope

These are scheduler and measurement checks on one VM. The 630-run held-out study evaluated an earlier binary. A performance estimate for the corrected build requires fresh calibration and a paired campaign on that build. [Previous campaign](../vm-reevaluation-20261210-RpyVrITt/summary.md)
