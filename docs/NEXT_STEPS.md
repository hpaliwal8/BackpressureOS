# Implementation roadmap

## Milestone 0: the required callback demo

- [x] `make check-kernel` confirms sched_ext + BTF.
- [x] Stock `scx_simple` runs in the guest.
- [x] `make bpf && make loader` succeeds against the matching Ubuntu 7.0 source.
- [x] BPF `bpos` attached; `state=enabled` and `ops=bpos`.
- [x] Benchmark worker threads enroll via `SCHED_EXT`.
- [x] Custom callback counters and trace captured, including a live VM screenshot.

Verified November 13, 2026; see [the validation record](VALIDATION.md).

## Milestone 1: Rust policy pipeline

- [x] Rust Cargo workspace with stage workers and bounded queues.
- [x] Predefined arrival traces and stage-cost cohorts.
- [x] Shared-memory snapshots and user-space 20ms policy.
- [x] Offline H1/H2 unit tests (`cargo test --workspace` passes all 9 workspace tests).
- [x] Dry-run CSV outputs and offline analysis scripts.
- [ ] Load/live-verify the BPF map writes in guest.
- [ ] Validate callback enqueue/dispatch and CPU share under weight steps.

## Milestone 2: Experiments

- [ ] Static weights and cost+frozen downstream ablation, calibrated on separate traces.
- [ ] H3 Linux nice-based adapter that uses same Rust policy outputs.
- [ ] CPU runnable-delay and stage-local request cohort instrumentation.
- [ ] Match vCPU affinity across all baselines and confirm actual contention.
- [ ] Profile map syscalls, controller CPU cost, scheduler callbacks, instrumentation perturbation.
- [ ] Compare random paired runs with confidence intervals and preserve negative/inconclusive results.

## Optional H4

Only if overhead profiling shows value, prototype kernel-side weight calculations and compare to the Rust controller. This is not necessary for the course minimum.
