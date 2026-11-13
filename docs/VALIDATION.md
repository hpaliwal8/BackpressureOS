# Validation record — November 13, 2026

**The November 13 custom-callback milestone passed inside the ARM64 Ubuntu VM.**
This establishes compilation, verifier acceptance, attachment, worker enrollment,
custom callback execution, and clean detachment. It does not establish a
performance improvement or correct CPU allocation under changing weights.

## Verified environment

- Ubuntu 26.04.1 LTS, `aarch64`, six guest vCPUs.
- Running kernel: `7.0.0-43-generic`; sched_ext, BTF and bpffs present.
- Matching Ubuntu source package: `linux-source-7.0.0=7.0.0-43.43`.
  The source Makefile identifies upstream `7.0.14` plus Ubuntu patches.
- Source tree: `/home/vboxuser/linux` points to `linux-7.0.0-43.43`.
- Rust/Cargo 1.100.0; Clang/LLD 21.1.8; bpftool 7.7.0; libbpf-rs 0.27.2.
- Powered-off VirtualBox checkpoint: `pre-nov13-kernel-validation`,
  UUID `0be71695-a260-4414-9b50-e95ad87b511c`.

## Observed results

| Check | Result |
|---|---|
| Release workspace build | Passed |
| Workspace unit tests | 9 passed, 0 failed |
| Userspace smoke run | All 75 requests completed; telemetry/controller CSVs written |
| Stock `scx_simple` | Enabled with `ops=simple`; counters increased; clean exit code 0 |
| Custom BPF and Rust loader builds | Passed |
| Custom scheduler | `state=enabled`, `ops=bpos` |
| Worker enrollment | All three stages registered real TIDs under `SCHED_EXT` |
| Final captured run (`custom-03`) | 12 enqueue callbacks, 233 running callbacks; 75/75 requests completed |
| Trace evidence | Five `BackpressureOS enqueue callback` messages |
| Custom loader cleanup | Exit code 0; scheduler disabled; no project pins remaining |

An earlier successful run (`custom-02`) recorded 22 enqueue and 223 running
callbacks and also detached cleanly. Counter totals vary with timing.

The final run began at `2026-11-13T06:35:54Z` (1:35 AM EST). See:

- [Actual VM screenshot](../results/nov13/milestone-live.png).
- [Final verification receipt](../results/nov13/custom-03/verification.json).
- [Loader log](../results/nov13/custom-03/loader.log),
  [worker log](../results/nov13/custom-03/benchmark.log), and
  [raw trace](../results/nov13/custom-03/trace.log).
- [Conventional Linux baseline](../results/nov13/custom-03/baseline_requests.csv)
  and [custom run](../results/nov13/custom-03/custom_requests.csv).

Both finite workloads use 75 requests, 25 per phase, 90 requests/s, capacity 8,
workers on CPUs 1–2, and the generator on CPU 0. These are functional checks
with equal initial weights, not a controlled performance experiment.
Calibration is performed separately for each invocation.

## Fixes required

- Moved Cargo `exclude` and `default-members` into `[workspace]`, allowing the
  separate loader project to build.
- Used Linux 7.0's `scx_bpf_task_set_dsq_vtime()` for both task-vtime writes.
- Read the stage-map index once with `READ_ONCE` and checked that same value
  before indexing the weights. The original reread failed the BPF verifier.
- Kept libbpf warnings/errors visible; `BPOS_LIBBPF_DEBUG=1` enables details.
- Canonicalized the kernel-source path and selected the installed bpftool in the
  build script. Installed the missing Rust toolchain and LLD in the VM.

The live snapshot stalled and cancellation left the guest suspended. The VM was
restarted and a powered-off checkpoint saved before any custom scheduler load.
A fresh kernel-source extraction passed its package checksum; builds and tests
were repeated after recovery. The failed verifier attempt is retained in
`results/nov13/custom-01` and `results/nov13/verifier-first.log`.

## Repeat the finite check

Inside the VM, with CPUs 0, 1, and 2 available:

```bash
cd ~/BackpressureOS
export LINUX_TREE="$HOME/linux"
cargo build --release --workspace
cargo test --workspace
make bpf
make loader
sudo python3 scripts/milestone.py \
  --output "results/nov13/run-$(date -u +%Y%m%dT%H%M%SZ)" --hold-seconds 30
```

The output directory must be new. The runner refuses to replace an existing
scheduler or project pins, captures a baseline and custom run, and detaches on
exit. `scripts/milestone-status.sh` displays live state alongside the chosen
run's logs. The VM is left with its ordinary Linux scheduler.

## Still unverified

Live controller map publishing, CPU-share response to weight steps, H1/H2
performance hypotheses, overhead, and the H3 `nice` adapter remain future work.
Other kernels and architectures have not been runtime-validated. The original
November 12 artifact was uncompiled; this record supersedes that initial status
for the verified VM only.
