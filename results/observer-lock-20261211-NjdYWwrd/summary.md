# Did observing the workers slow BP-OS down?

Moving the observer’s Linux statistics reads outside the pipeline lock cut the average time it held that lock by **98.4%** for both policies. The full scheduler showed **no clear improvement in request completion**. The new runs also failed to reproduce the size of December’s slowdown with the original locking behavior. [Paired results](effects.json) · [December evaluation](../vm-reevaluation-20261210-RpyVrITt/summary.md)

All **120 timed runs** passed, covering 226,800 requests at 105 requests/s. Each of the 30 original workload traces ran under all four configurations in a randomized, balanced order. The controller, BPF scheduler and loader binaries matched December byte for byte. Both observer settings shared the same new benchmark binary and timing instrumentation. [Frozen design](protocol.md) · [Plan and hashes](campaign/plan.json) · [Verification](verification.json)

| Policy and observer setting | Mean lock time per observer pass | Mean unfinished-request area |
|---|---:|---:|
| Cost only, reads inside lock | 68.92 µs | 3,940 request-ms |
| Cost only, reads outside lock | 1.13 µs | 9,404 request-ms |
| Full, reads inside lock | 82.99 µs | 5,910 request-ms |
| Full, reads outside lock | 1.30 µs | 6,539 request-ms |

The score adds up time that requests spend unfinished during the five workload changes. Lower is better. Each table entry gives the 30 whole runs equal weight. Lock times count each published pass once during the workload. Every matched block had a lower mean lock time with the outside observer for both policies. [Per-run measurements](run-metrics.csv)

| Paired comparison | Mean difference in request-ms | Unadjusted 95% interval |
|---|---:|---:|
| Full minus cost only, reads inside | +1,970 | −1,045 to +6,264 |
| Full minus cost only, reads outside | −2,866 | −7,630 to +1,774 |
| **Change in the full-minus-cost gap, outside minus inside** | **−4,836** | **−12,744 to +1,708** |
| Outside minus inside for full alone | +629 | −4,072 to +4,659 |
| Outside minus inside for cost only | +5,465 | +1,686 to +9,739 |

The full policy’s relative score improved in 19 of the 30 blocks, with a median change of −3,709 request-ms. The interval for the planned change in the gap includes zero. Most of the change in the mean gap came from the cost-only score getting worse with the outside observer. Its secondary interval excludes zero. The absolute full-policy score changed little relative to its uncertainty. Shorter lock holds alone do not demonstrate shorter waits. [Individual block contrasts](paired-blocks.csv) · [Bootstrap estimates](effects.json)

December’s mean full-minus-cost gap was +18,732 request-ms. On the same schedules, the new inside-lock control produced +1,970. On December’s worst trace, block 23, the original gap was +294,686. Its two new gaps were +1,199 inside and −826 outside. The unusually slow execution did not recur even with the reads inside. Its cause remains unresolved. [Original matched runs](../vm-reevaluation-20261210-RpyVrITt/evaluation/analysis/run-metrics.csv) · [New matched runs](run-metrics.csv)

The guest’s workers still shared one virtual CPU. Moving the reads also changes when OS state is sampled relative to queue state. The experiment measured observer lock time and end-to-end request timestamps. It did not record individual workers’ mutex wait times or the host’s CPU cap and load. [Guest load record](guest-load.csv) · [Raw timed runs](campaign/runs/)

All nine live correctness cases, 33 Rust tests and 168 Python tests passed. Two additional short traced runs verified that the kernel consumed the published weights in both observer settings. These traces are separate from the performance sample. [Correctness suite](correctness/verification.json) · [Rust tests](rust-tests.log) · [Python tests](python-tests-with-plotting.log) · [Inside-lock kernel check](kernel-check-inside/integration.json) · [Outside-lock kernel check](kernel-check-outside/integration.json)

Run `python3 results/observer-lock-20261211-NjdYWwrd/analyze.py` from the project root to verify the archived inputs and regenerate the tables of per-run measurements and paired effects.
