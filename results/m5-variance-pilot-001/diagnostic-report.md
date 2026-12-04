# Contended variance-pilot diagnostic — November 30, 2026

The large pilot variance is concentrated in the last transition window of `b03-contended-full`. That window contains a sharp increase in recorded computation CPU per completion across all three stages, followed by ingress backlog and latency spikes. Controller and observation costs also increase during the same interval. The saved evidence supports this sequence; it does not identify the underlying cause or separate policy/cache/preemption effects from VM or system interference.

This audit examines all three contended cost/full pilot pairs. All six runs remain valid recorded attempts. **No run was excluded, no label or tuning changed, and the frozen 30-block / 630-run evaluation plan remains unchanged. No held-out outcomes were inspected.** Read work ran on CPU 4. The companion [diagnostic JSON](diagnostic-report.json) preserves computed intervals, raw-counter deltas, methods and 112 input hashes.

## Pair-level result and the capped planning calculation

Primary area is each run’s mean of five 1.5 s intended-arrival transition windows, in request·ms. Lower area is preferable; the difference below is full minus cost.

| Pilot block | Cost area | Full area | Paired difference |
|---|---:|---:|---:|
| 1 | 1263.191 | 1285.841 | +22.650 |
| 2 | 1666.630 | 1283.972 | -382.659 |
| 3 | 1289.315 | 7180.612 | +5891.297 |

The three differences have sample SD **3,511.121 request·ms**, while mean cost-only area is **1,406.379 request·ms**. Recomputing the preserved planning rule, `ceil((1.96 × SD / (0.10 × mean_cost))²)`, gives **2,395 blocks**. The predeclared maximum therefore selects **30 blocks per regime**, for **630 runs** across three regimes and seven modes. This is a capped exploratory precision calculation from only three pairs.

Using that same pilot SD at 30 blocks gives an approximate half-width of **1,256.438 request·ms**, or **89.34% of the pilot cost mean**, rather than the target 10%. This is a planning warning, not a prediction of the eventual held-out confidence interval. The cap and all pairs remain in the [repetition decision](repetition-plan.json); no post hoc exclusion was used to improve the precision estimate.

## Fixed work, completion and CPU accounting

Each run completed all **1,890 requests**, each with **3,600,000 fixed operations** across the three stages. Each within-block pair has identical manifest bytes. All six run and integration receipts passed, and all drained in approximately 18.000 s from the first intended arrival. A transient backlog can recover before the offered workload ends, so similar final drain times coexist with very different tail latency and transition area.

| Run | Worker CPU / request, ms | Compute CPU / request, ms | Worker CPU A/B/C, s | p99 latency, ms |
|---|---:|---:|---|---:|
| [b01-cost](runs/b01-contended-cost/integration.json) | 7.5061 | 7.4535 | 4.777 / 4.700 / 4.709 | 11.422 |
| [b01-full](runs/b01-contended-full/integration.json) | 7.5506 | 7.4943 | 4.810 / 4.729 / 4.732 | 12.125 |
| [b02-cost](runs/b02-contended-cost/integration.json) | 7.6894 | 7.6320 | 4.892 / 4.821 / 4.820 | 58.672 |
| [b02-full](runs/b02-contended-full/integration.json) | 7.5967 | 7.5414 | 4.840 / 4.762 / 4.755 | 11.973 |
| [b03-cost](runs/b03-contended-cost/integration.json) | 7.6185 | 7.5625 | 4.850 / 4.767 / 4.781 | 16.345 |
| [b03-full](runs/b03-contended-full/integration.json) | 7.8751 | 7.8183 | 5.024 / 4.966 / 4.894 | 308.427 |

Computation CPU is measured around the fixed-operation burn and posted when each stage computation completes. Worker CPU additionally includes that thread’s other work. In block 3, full’s whole-run computation CPU/request is about **3.38%** above cost, while its late phase is much more affected. The data demonstrates variation in recorded execution cost even with identical operation counts. It does not measure hardware frequency, instructions retired, host steal time or exact per-request computation duration.

## Location and shape of the block-3 episode

| Transition window after first intended arrival | Cost area, request·ms | Full area, request·ms |
|---|---:|---:|
| 3–4.5 s | 1271.905 | 1299.476 |
| 6–7.5 s | 1297.540 | 1312.011 |
| 9–10.5 s | 1304.366 | 1303.830 |
| 12–13.5 s | 1297.720 | 1314.413 |
| 15–16.5 s | 1275.044 | 30673.329 |

The final **15–16.5 s** window contributes **99.80%** of block 3’s total paired window-area difference. The audit independently recomputed every primary window directly from intended-arrival/completion lifetimes and matched the saved integer-nanosecond areas exactly.

| Interval | Full sum of stage compute costs, ms/completion | Cost sum, ms/completion | Full stage-C completed-computation delta | Full sampled queue maxima A/B/C |
|---|---:|---:|---:|---|
| 14–15 s | 7.537 | 7.537 | 105.1 | 1 / 0 / 0 |
| 15–15.5 s | 10.078 | 7.527 | 38.1 | 7 / 2 / 0 |
| 15.5–16 s | 14.496 | 7.524 | 34.0 | 8 / 7 / 3 |
| 16–16.5 s | 8.749 | 7.514 | 55.3 | 8 / 8 / 4 |
| 16.5–17 s | 8.913 | 7.552 | 56.9 | 8 / 6 / 3 |
| 17–17.5 s | 7.831 | 7.547 | 62.8 | 8 / 7 / 2 |
| 17.5–17.99 s | 7.549 | 7.551 | 66.9 | 6 / 5 / 2 |

The table interpolates cumulative stage computation CPU and completion counts at the interval endpoints, then divides each stage’s CPU delta by its count delta. It summarizes costs posted during the interval; computations may have begun before an endpoint. The approximately 20 ms sampling cadence limits boundary precision, and fractional completion deltas are interpolation results. These values are diagnostic summaries, not a new primary estimator.

At **15.5–16 s**, the full run’s stage costs are approximately **5.128 / 6.060 / 3.308 ms**, summing to **14.496 ms**; paired cost is **2.517 / 3.338 / 1.670 ms**, summing to **7.524 ms**. The full run completes roughly **34 stage-C computations** over this half-second, against a nominal offered rate of 52.5 requests per half-second. All workers continue receiving CPU; their sampled CPU-service deltas sum to about 0.489 s during this 0.5 s interval.

Ingress is first sampled full at **15.508 s** and accumulates **1.930 s** of sampled full dwell. Queue maxima are **8/8/4**; maximum unfinished work reaches **35 requests at 15.953 s**. The largest recorded latency is **328.721 ms**, for request 1650, intended at 15.714 s. Requests with latency above 50 ms extend from intended times **15.315–17.733 s**. The run subsequently catches up and finishes near 18 s. The primary metric includes waiting before admission to the bounded ingress queue.

The first request of the final cohort reached A/B/C only **1.193 / 3.774 / 7.074 ms** after its intended boundary. The cost increase and backlog therefore develop after that first cohort-entry event. Small stage-entry lags do not establish low latency for every later request in the cohort. No stage-output-wait frame was captured in this run; finite sampling does not rule out brief blocking between observations.

Block 2 also contains smaller irregularity in the control condition: cost’s last two transition areas are **2,060.838** and **2,411.746 request·ms**, versus roughly 1,260–1,310 in its first three windows. Its phase-4 first-request lags reach **11.383 / 34.644 / 47.724 ms**, and its final-cohort first-half-second compute-cost sum is **8.879 ms**. This control-side variation is retained in the SD; irregular timing is not confined to the large full-policy episode.

## Controller behavior, freshness and concurrent measurement costs

All measured episode ticks remain `health=healthy`. There is no expiry, source/worker identity fallback or counter regression during the episode. Initial mapping/unhealthy/generation/cold-start rows and final terminal rows occur as expected. In block 3 full, maximum observation age is **30.933 ms**, maximum controller tick gap **24.586 ms**, and maximum observation gap **41.183 ms**, all well below the 250 ms observation TTL. These diagnostics do not provide a real-time cadence guarantee.

| Run | Controller CPU, ms | Observer thread CPU, ms | Maximum observation age, ms | Maximum controller gap, ms |
|---|---:|---:|---:|---:|
| b01-cost | 121.667 | 139.407 | 20.577 | 21.890 |
| b01-full | 128.096 | 142.749 | 21.669 | 21.907 |
| b02-cost | 130.270 | 148.335 | 25.825 | 22.211 |
| b02-full | 129.186 | 138.464 | 21.989 | 21.833 |
| b03-cost | 119.392 | 136.597 | 21.245 | 21.922 |
| b03-full | 172.535 | 171.682 | 30.933 | 24.586 |

At 15.5–16 s, mean requested/read-back weights are approximately **1030/1270/699** in full and **1008/1274/718** in cost. These rounded sample means are not single publication tuples. No conspicuous extreme allocation accompanies the largest compute-cost increase. Healthy published vectors obey their validity constraints, but the pilot has no kernel ring trace, so actual per-dispatch consumption and service cannot be reconstructed for this episode. Earlier integration establishes that mechanism separately.

The same half-second records **29.259 ms** of controller CPU in full versus **2.313 ms** in cost; full’s preceding 14–15 s interval used only 4.526 ms over a full second. Mean observation acquisition duration rises to **385.353 µs** versus **34.210 µs** in cost, and mean backend-update duration is **35.377 µs** versus **2.215 µs**. These concurrent increases on control CPU 0 support a broader execution-cost disturbance as a hypothesis. They do not identify whether it came from host scheduling, frequency, guest kernel work, cache/preemption interactions or another source. Acquisition duration is elapsed time and is not itself observer CPU.

## Whole-run system-counter evidence and limits

| Run | CPU 1 busy, s | CPU 0 busy, s | CPU 2–5 combined busy, s | Guest reported steal ticks | Context switches |
|---|---:|---:|---:|---:|---:|
| b01-cost | 14.04 | 2.14 | 0.31 | 0 | 54328 |
| b01-full | 14.16 | 2.28 | 0.34 | 0 | 54786 |
| b02-cost | 14.41 | 2.45 | 1.16 | 0 | 60704 |
| b02-full | 14.17 | 2.33 | 0.48 | 0 | 57653 |
| b03-cost | 14.26 | 2.21 | 0.48 | 0 | 56646 |
| b03-full | 14.69 | 2.28 | 1.65 | 0 | 55840 |

The preserved `/proc/stat` snapshots bracket the supervised run, including setup and cleanup. Busy above is user + nice + system + irq + softirq, converted with USER_HZ=100; guest fields are not double-counted. These coarse counters need not match thread clocks exactly. Block 3 full has more recorded CPU 2–5 activity (**1.65 s**) than its cost partner (**0.48 s**), but there is no phase-local system trace to place that activity inside the 15.5–16 s episode or attribute it to a process. CPU 0’s whole-run softirq time is not unusually high in full.

All six guest steal deltas are zero. That only describes the exported guest counters; it does not establish that host scheduling interference or host-frequency variation was absent. There are no host, frequency, thermal, cycle, instruction, perf or guest per-request compute traces sufficient to identify a root cause.

## Evidence integrity and interpretation

All six manifests, planned constants, binary manifests, archived frozen runner-source hashes, archived runtime-source bytes, campaign receipt hashes and integration raw-input hashes match their committed evidence. Runtime source manifests are identical across the six runs. The audit also rechecked all **126 input hashes** named by the preserved repetition decision. Every workload completed; no truncated trace, health failure or observed counter regression explains the large area. All six integration results correctly retain the shared limitation that kernel consumption was not recorded in these diagnostics-off runs.

The strongest supported interpretation is a localized rise in measured execution cost, coinciding with control-side cost increases, that creates backlog at the fixed offered rate. Full’s requested weights respond without an evident invalid-vector or freshness failure. Policy-induced cache/preemption effects, changes in system activity and unobserved VM conditions remain hypotheses; this observational comparison cannot separate them. There is no basis here to label the pair invalid, to remove it, or to claim that queue feedback caused or prevented the episode.

The report should retain the cap warning: 30 blocks is the predeclared feasible limit, and the pilot precision target was not met by that planning calculation. The held-out paired analysis must report its own uncertainty and all planned attempts. This diagnostic audit changes neither the frozen design nor any performance claim.
