# Independent completed-campaign review

Fresh evaluation003 is complete: **630/630 usable runs, 30 paired blocks per condition, zero accepted nice lifecycle skips.** All 15 absolute and all 15 relative 95% intervals include zero. The hypotheses are not demonstrated; equivalence is not established.

Independent checks exactly reproduced all 30 point estimates and confidence intervals, all 84 grouped secondary mean/SD/min/max summaries, and all 1,785 diagnostic group rows. The frozen design check is clean; analysis sources, seven helpers, four binaries and all 1,260 status-bound receipt/integration hashes match. The predefined trace and derived artifact hashes also check. No workloads or outcome-based exclusions were introduced.

## Paired primary effects

Negative favors the named treatment. Absolute units are request·ms. Relative values are the mean of 30 pair-specific percentages, not the percentage change of grand means. Intervals are unadjusted 95% paired percentile bootstrap intervals (20,000 resamples).

| Regime | Treatment − control | Absolute mean [95% CI] | Mean paired % [95% CI] |
|---|---|---:|---:|
| quiet | cost − static | -320.30 [-1107.54, 110.36] | 5.71% [-5.62, 18.89] |
| quiet | full − cost | -48.62 [-124.37, 0.92] | -3.77% [-9.22, 0.26] |
| quiet | full − frozen | -94.52 [-273.75, 0.30] | -3.75% [-10.01, 0.13] |
| quiet | equal − linux | -7.50 [-18.03, 1.04] | -1.06% [-2.57, 0.25] |
| quiet | full − nice | -1.86 [-11.30, 7.30] | -0.16% [-1.66, 1.34] |
| contended | cost − static | -506.76 [-1923.11, 358.64] | 8.77% [-7.82, 26.91] |
| contended | full − cost | -84.66 [-441.85, 215.37] | 5.00% [-8.06, 19.49] |
| contended | full − frozen | -1225.74 [-3245.85, 7.24] | -1.48% [-17.88, 16.03] |
| contended | equal − linux | -1158.48 [-2948.66, 54.36] | -0.67% [-19.60, 22.52] |
| contended | full − nice | -922.96 [-2705.25, 101.82] | -1.02% [-15.66, 14.71] |
| queue_building | cost − static | 9119.55 [-13117.81, 28424.63] | 2.86% [-1.06, 6.86] |
| queue_building | full − cost | -12102.78 [-27956.24, 1505.61] | -2.09% [-5.11, 0.64] |
| queue_building | full − frozen | -1911.75 [-13216.40, 8676.07] | -0.04% [-2.41, 2.24] |
| queue_building | equal − linux | -2745.68 [-13571.12, 8917.42] | -0.34% [-2.72, 2.30] |
| queue_building | full − nice | -2926.60 [-15520.12, 8860.13] | -0.23% [-2.93, 2.38] |

## Secondary whole-run means

Each cell averages 30 run summaries. p95/p99 are means of run quantiles, not pooled quantiles. These values have no new significance test.

| Regime | Mode | Mean latency ms | p95 ms | p99 ms | Completed/s |
|---|---|---:|---:|---:|---:|
| quiet | linux | 10.217 | 11.297 | 15.095 | 40.031 |
| quiet | equal | 10.204 | 11.466 | 16.935 | 40.031 |
| quiet | static | 16.683 | 50.528 | 65.953 | 40.032 |
| quiet | cost | 10.633 | 11.547 | 31.669 | 40.032 |
| quiet | frozen | 21.626 | 99.250 | 134.180 | 39.814 |
| quiet | full | 10.226 | 11.312 | 15.336 | 40.031 |
| quiet | nice | 10.252 | 11.296 | 15.864 | 40.031 |
| contended | linux | 16.911 | 54.841 | 87.294 | 105.005 |
| contended | equal | 9.969 | 19.533 | 48.513 | 104.992 |
| contended | static | 13.174 | 38.340 | 70.800 | 104.952 |
| contended | cost | 10.289 | 24.126 | 51.538 | 104.981 |
| contended | frozen | 16.726 | 58.948 | 92.429 | 105.006 |
| contended | full | 10.742 | 26.832 | 59.339 | 105.005 |
| contended | nice | 16.422 | 44.535 | 75.971 | 104.864 |
| queue_building | linux | 2069.070 | 3874.452 | 4049.867 | 130.554 |
| queue_building | equal | 2054.026 | 3859.690 | 4020.711 | 130.795 |
| queue_building | static | 2061.802 | 3857.318 | 4014.973 | 130.702 |
| queue_building | cost | 2116.953 | 3932.485 | 4089.377 | 130.371 |
| queue_building | frozen | 2074.767 | 3921.992 | 4084.880 | 130.422 |
| queue_building | full | 2051.150 | 3842.232 | 4009.611 | 130.790 |
| queue_building | nice | 2059.470 | 3822.588 | 3978.831 | 131.049 |

## Explanatory observations

- The absolute and percentage H1 point estimates have opposite signs in quiet and contended. This is expected for distinct estimands: arithmetic mean absolute paired differences versus mean pair-specific percentage changes, each with its own control denominator. Percentage estimates are not ratios of condition grand means.
- Queue-building offered work exceeds measured one-CPU capacity: full mode uses about 7.647 ms of total stage CPU per completed request, corresponding approximately to 130.8 requests/s, while the offered rate is 160/s. All modes deliver roughly 130.37–131.05 requests/s after full drain.
- Full feedback changes sampled queue/runnable patterns: compared with cost mode, downstream-full A sleep falls from 11.29% to 0.446%, B queue-full dwell from 33.00% to 2.626%, and sampled two-or-more-runnable dwell rises from 97.27% to 99.60%. A queue remains full about 97.87%; cumulative runnable delay rises. These are descriptive associations, not causal mediation estimates or CPU reservations.
- In queue-building full mode, offered-to-stage-observation mean transition lags are A/B/C 1.976/2.022/2.046 s. Healthy observation-to-backend-end lag averages 10.515 ms; the mean per-run p99 is 20.566 ms. The much larger cohort lag is consistent with overload and delayed admission/queueing; the evidence does not uniquely decompose those causes.
- Quiet and contended per-run latency summaries have substantial tails/dispersion in some conditions. The full-support CDF export retains all observations, including maxima 3503.650 ms (quiet), 856.342 ms (contended), and 6336.220 ms (queue-building). No host-interference cause is established and no outlier or block is excluded.
- The predefined illustration is b01-queue_building-full. Its A cohort lag grows from 0.623 s at offered phase1 to 3.647 s at phase5, and C lag grows from 0.707 s to 3.708 s. CPU service shifts accompany stage-local cohort changes; this single trace is illustrative and was not selected for a favorable effect.

## Interpretation limits

- Thirty paired whole blocks per regime/comparison; request events, transitions and observer samples are not independent experimental replicates.
- Intervals are 20,000-resample paired percentile 95% intervals, unadjusted across 15 related contrasts sharing conditions. All intervals and point estimates were independently reproduced exactly with their recorded seeds.
- A single shared ARM64 VM and serial run order limit independence/generalization. The bootstrap does not remove host/VM variation or prove equivalence, absence of an effect, or general performance guarantees.
- Mean per-run p95/p99 latency and throughput are secondary descriptive summaries, not pooled request quantiles and not additional tested treatment effects.
- Queue, sleeping and OS-R dwell use sampled state and zero-order hold. Worker state3 alone is an output path; the narrower sleeping/full-downstream proxy still does not establish an exact kernel blocking cause.
- Cumulative CPU and runnable-delay accounting can lag, include startup scope and exclude some final cleanup. Healthy backend completion/readback timing is not actual kernel consumption timing; fresh003 has kernel ring diagnostics off.
- Prior interrupted campaigns remain preserved and contribute no raw runs to fresh003. The new run_campaign durability change was frozen beforehand and affects inter-run I/O/spacing; binaries and measured-workload helpers are unchanged.

The full quantitative values, provenance hashes, diagnostic figures and independent recomputation receipt are in `review-telemetry.json` and `review-telemetry-checks.json`. The original analysis and raw run evidence were not modified.
