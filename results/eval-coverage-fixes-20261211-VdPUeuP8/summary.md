# Evaluation fixes and four-phase calibration

All 48 fresh calibration trials passed on the ARM64 Linux guest and restored its scheduler. They completed 58,560 requests and selected static weights `1000,1000,1000` and frozen multipliers `1,1,1.25` for the current binaries. Replaying all 630 December held-out trials reproduced the 15 paired results byte for byte. The new trials establish calibration settings. The held-out performance evidence still comes from December's build. [Calibration selection](calibration/selected-constants.md) · [Raw trial receipts](calibration/campaign-status.json) · [Replayed effects](primary-replay/paired-effects.csv)

## When the new workload reached the workers

Each calibration run scored C-to-A, A-to-B and B-to-C moves of the most expensive stage, once each. Every direction was scored 48 times. The table counts how often the newly most expensive stage first started its new work before the 1.5-second external score window closed. Each cell contains 16 trials.

| Offered requests/s | C to A | A to B | B to C |
|---:|---:|---:|---:|
| 40 | 16 | 16 | 16 |
| 105 | 16 | 16 | 16 |
| 160 | 8 | 0 | 0 |

At 160/s, queued older work consumed the entire window for the last two transitions in every calibration trial. The outcome includes that user-visible backlog. New pilot and evaluation plans require the same four binary hashes and a selection receipt covering all three scored transitions. Both planners accepted the fresh selection. The selector also reproduced the original December constants under their original design. [Frozen calibration plan](calibration/plan.json) · [Verification](verification.json) · [Historical selection replay](archived-calibration.json)

## What the December diagnostics now measure

At 105/s, the December Linux controls had two or more workers marked runnable for 69.94% of sampled time, while two or more requests were unfinished for 26.66% of the workload interval. The corresponding values were 24.86% and 1.41% at 40/s, and 86.31% and 99.95% at 160/s. The exact unfinished-request duration bounds the opportunity for two different stages to advance work. Each percentage is a mean across 30 run-level fractions. [Diagnostics by load and policy](verified-diagnostics/diagnostic-groups.csv)

Each stage now has a recorded window end, a flag for whether the leading request reached it and the time remaining after its arrival. Initial cohorts have blank window fields. Starts exactly at the end contribute zero time. At 160/s, stage A missed 121 of 150 December full-policy windows and 123 of 150 cost-only windows. All 3,150 scored windows and 21 load-by-policy groups were checked. The exporter accepted both the archived analysis and the current replay. [Per-window data](verified-diagnostics/stage-cohort-lags.csv) · [Per-run totals](verified-diagnostics/diagnostic-runs.csv) · [Input hashes](verified-diagnostics/input-hashes.json)

## Accounting and grant checks

- The virtual-time verifier now checks every physical return of a continuously enrolled worker. It permits forward wakeup adjustments and unsigned wrap. The preserved fault that resets virtual time at each physical run failed at all 7,131 affected boundaries. Both genuine full-policy pipeline traces passed, including the blocking stress case. [Gate replay](verification.json) · [Preserved faults and original raw inputs](../policy-eval-audit-20261211-lhvjBu4U/summary.md)
- Eight genuine publication and allocation probes passed. All 22,847 bracketed independent thread-clock samples agreed with the corresponding worker's kernel counters. The altered trace with zero CPU charged to stage C failed its worker check. [Verified per-worker counts](verification.json)
- In settled competition phases, the probe now reports actual CPU consumed by fully observed, exhausted 1 ms grants that end in a physical switch. The three archived competition trials contained 12,099 such grants. Of these, 11,290 used at least 1.5 ms of CPU. The per-phase medians matched the independent audit and were approximately 2 ms throughout. [Per-phase service](verification.json) · [Raw competition trials](../solo-dispatch-fixes-20261211-ovGmoP60/final/competition-repeat/)

The analysis environment passed all 194 Python tests. The verification script checks both corrupted traces, the original traces, the paired effects, diagnostic totals and the live calibration. It also prepares one-block pilot and evaluation plans in temporary directories to check the selection contract. Run `python3 results/eval-coverage-fixes-20261211-VdPUeuP8/verify.py` from this checkout to repeat these checks. [Test log](python-tests-analysis-env.log) · [Replay script](verify.py)
