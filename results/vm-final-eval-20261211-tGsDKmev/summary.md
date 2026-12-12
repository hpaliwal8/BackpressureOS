# BP-OS VM evaluation

All 630 held-out trials passed, completed 1,152,900 requests and restored the guest scheduler. Each comparison used 30 matched workload pairs. Adding live queue feedback to measured cost showed no clear benefit at any of the three arrival rates. At 160 requests/s, a calibrated fixed downstream bias had a lower unfinished-request score than live queues. [Verification](verification.json) · [Raw runs](evaluation/runs/)

## What did live queue feedback change?

Both policies use measured CPU cost. The full policy also responds to live queue pressure. The score counts unfinished requests over the 1.5 seconds after each offered workload change, averaged over five changes per run. A smaller score means less work waited or remained in service.

| Offered requests/s | Full minus cost-only score (request-ms) | 95% interval (request-ms) |
|---:|---:|---:|
| 40 | −18 | −94 to +46 |
| 105 | −528 | −5,166 to +3,941 |
| 160 | +8,341 | −7,207 to +24,831 |

Across all 15 planned comparisons, 0 intervals fell entirely below zero, 1 entirely above zero, and 14 included zero. These intervals resample whole pairs and are unadjusted for multiple comparisons. [All paired differences](evaluation/analysis/paired-effects.csv) · [Per-run outcomes and throughput](evaluation/analysis/run-metrics.csv)

The single interval above zero was for full minus frozen at 160 requests/s. Live queues added 18,880 request-ms on average, with an unadjusted 95% interval of +445 to +39,052. Dividing by the 1,500 ms window, that is **12.6 more unfinished requests on average**, with an interval of 0.3 to 26.0 more. Both policies adapted to CPU cost. The control used a fixed 1.5× multiplier on stage C. [Paired differences](evaluation/analysis/paired-effects.csv) · [Calibrated controls](calibration/selected-constants.md)

The pilot estimated 62 pairs would be needed at 105 requests/s for the planned precision. The budget allowed 30. Small effects may remain unresolved. [Pilot decision](pilot/repetition-plan.json)

## When could the policy help?

At 40 requests/s under the full policy, at least two workers were runnable for 0.61% of sampled time. That fraction reached 99.16% at 160 requests/s. At that load, the workers used 8.787 ms of CPU per request and finished 113.81 requests/s. In 123 of 150 scoring windows, stage A had yet to start a request from the new phase when the window ended. B's queue was full for 3.55% of sampled time under the full policy and 41.89% under the fixed bias. Emptying that local queue did not translate into fewer unfinished requests end to end. These observations describe where and when work waited. [Diagnostic groups](evaluation/diagnostics/diagnostic-groups.csv)

In the separate busy-worker test, stage B received 50.007% of worker CPU time when asked for 50%. All three confirmation trials passed, with a maximum settled error of 0.036 percentage points. Seven of nine attempts passed overall. Two earlier attempts missed a sampling deadline and are included in the evidence. [Confirmation series](steps-confirmation/verification.json) · [First series](steps/verification.json) · [Second series](steps-repeat/verification.json)

## Scope and evidence

The study ran 48 verified calibration trials on these binaries and 18 fresh pilot trials before releasing the held-out plan. Seven policies replayed the same workloads within each block. [Frozen inputs](freeze.json) · [Evaluation plan](evaluation/plan.json) · [Run chronology](stages.jsonl)

Three synthetic pipeline workers shared guest CPU 1 on ARM64 VirtualBox with Linux 7.0.0-48-generic. The controller and producer used guest CPU 0. The host CPU cap and load were unavailable, and the study had no physical Linux comparison. [Guest load](guest-load.csv) · [Queue and CPU diagnostics](evaluation/diagnostics/diagnostic-groups.csv) · [End-to-end latency distributions](evaluation/latency-distributions/latency-cdfs.pdf)

A second offline analysis reproduced the paired-effects and diagnostic-group CSVs byte for byte. The presentation command also ran on the same guest, displayed all three enrolled workers and completed all 1,500 demo requests with clean teardown. [Report metric checks](report-audit-rVqkFmqS/report-verification.json) · [Offline reproduction](reproduction/verification.json) · [Live rehearsal](terminal-rehearsal.json) · [Build and run instructions](REPRODUCE.md) · [Five-page report](../../output/final-report/build-final-008/main.pdf) · [Hosted demo](https://backpressure-os-scheduler.brave-eel-2028.chatgpt.site)

The implementation package includes the evaluated source, build and run instructions, calibrated settings, and all 15 paired estimates. [Download the implementation](../../output/final-report/build-final-006/implementation.zip)
