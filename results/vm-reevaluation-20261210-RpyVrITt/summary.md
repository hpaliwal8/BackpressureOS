# December VM evaluation

The updated controller completed all 630 held-out runs and all 15 planned comparisons. Every run completed its requests, passed validation and restored the guest scheduler. No primary comparison established a reduction in unfinished-request area. At 105 requests/s, live queue feedback increased the area compared with cost alone. [Verification](verification.json) · [Paired results](evaluation/analysis/paired-effects.csv)

## What adding queue feedback changed

The two policies shared the same BPF scheduler and both used measured CPU cost. Only the full policy adjusted weights for live queues. Each cell below compares 30 pairs of entire runs. The unit is request-ms of unfinished work in the 1.5 seconds after an offered-workload change, averaged over five changes per run. A negative difference favors adding queue feedback.

| Offered rate | Full minus cost alone | Unadjusted 95% interval |
|---|---:|---:|
| 40 requests/s | +23 | −99 to +169 |
| 105 requests/s | +18,732 | +1,571 to +43,301 |
| 160 requests/s | −8,641 | −30,839 to +14,750 |

At the middle load the full policy had a higher score in 17 of 30 pairs. The median paired difference was +294 request-ms. The largest was +294,686. All pairs are included. A few large differences affected the mean substantially. Across the five comparisons and three loads, 14 of the 15 primary intervals included zero. The 15 unadjusted intervals are exploratory. The 30-block cap was below the pilot’s 84-block precision estimate for the middle load. [Whole-block estimates](evaluation/analysis/analysis.json) · [Repetition plan](pilot/repetition-plan.json)

## What ran

- The calibration stage passed 48 runs. It selected static weights of 1000, 1000, 1000 and frozen multipliers of 1, 1, 1.25. The 18-run variance pilot passed. Both finished before the held-out trials. [Calibration selection](calibration/selected-constants.md) · [Stage receipts](stages.jsonl)
- Seven conditions each ran in 30 matched blocks at each load. The study completed 1,152,900 held-out requests. The workload traces had fresh seeds and were disjoint from the November study, calibration and pilot. [Frozen build](freeze.json) · [Evaluation plan](evaluation/plan.json) · [Raw runs](evaluation/runs/)
- The Linux baseline had at least two runnable workers for approximately 25%, 70% and 86% of the observed time at 40, 105 and 160 requests/s respectively. All 21 load-by-policy diagnostic groups were complete. [Diagnostics](evaluation/diagnostics/diagnostic-groups.csv)

## Scope

These measurements cover three synthetic workers sharing guest CPU 1 on ARM64 VirtualBox. Guest CPU 0 ran the controller and producer. The guest kernel was 7.0.0-44-generic. The study recorded guest load throughout. The Mac host's processing cap and load were unverified, and a native Linux host was unavailable. [Guest load](guest-load.csv) · [Environment notes](environment-notes.md)

November’s campaign used different binaries, a different kernel revision and a separately calibrated fixed-weight control. Its latest replay validated 629 of 630 runs and 14 complete comparisons. The two campaigns are reported independently. [November recheck](../startup-policy-recheck-20261210-LIXmESY6/archive-replay.json)
