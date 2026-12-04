# The Linux sched_ext milestone — November 13

**Run inside the ARM64 Linux VM.** The callback milestone was verified on
November 13 with Ubuntu kernel **7.0.0-43-generic** and matching source package
**7.0.0-43.43**. This derives from Linux v6.17's `scx_simple` and now uses Linux
7.0's task-vtime setter. Other kernels are unverified.
See [the validation record and screenshot](VALIDATION.md).

November 30 continuation: coherent publication and repeated CPU-allocation
response are now verified. Use [the M1/M2 protocol and finite runners](WEIGHT_PUBLICATION.md)
for the current 32-byte map ABI and raw evidence. The historical callback
instructions below remain useful for a short attachment check.

After building, the finite automated check is:

```bash
sudo python3 scripts/milestone.py \
  --output "results/nov13/run-$(date -u +%Y%m%dT%H%M%SZ)" --hold-seconds 30
```

This records a conventional Linux baseline, worker enrollment, custom callback
evidence, and cleanup. It requires guest CPUs 0, 1, and 2 and a new output
directory. Manual steps follow below.

## 1. Check the VM

```bash
bash scripts/check-kernel.sh
```

Look for `CONFIG_SCHED_CLASS_EXT=y`, BTF at `/sys/kernel/btf/vmlinux`, a populated `/sys/kernel/sched_ext`, and a mounted `/sys/fs/bpf`. The guest needs root privileges for loading.

Install Rust (`rustup`), Clang with the BPF backend, `bpftool`, `pahole`, `libelf-dev`, `zlib1g-dev`, `libbpf-dev`, `make`, and LLVM components. Distro package names differ. For Ubuntu/Debian, a likely starting point:

```bash
sudo apt update
sudo apt install clang llvm libbpf-dev libelf-dev zlib1g-dev \
    bpftool dwarves make pkg-config gcc git lld
```

The verified guest uses the `rustup` Ubuntu package followed by
`rustup toolchain install stable --profile minimal --component rustfmt,clippy`.
Install the matching source with
`sudo apt install linux-source-7.0.0=7.0.0-43.43` and extract it under `~/linux`.

## 2. First prove a stock kernel example works

From a Linux source tree corresponding to your running guest kernel, build and run `tools/sched_ext/scx_simple`. The custom project should not be blamed for a guest that cannot load a stock example. Check whether the distro's kernel source includes matching downstream patches.

## 3. Build the custom BPF object

```bash
export LINUX_TREE="$HOME/linux"  # exact compatible source tree
make bpf
make loader
```

`make bpf` copies `scx_bpos.bpf.c` and the shared wire header into `$LINUX_TREE/tools/sched_ext/`, then builds the BPF object using that tree's Makefile and BTF. **It does not edit the kernel's Makefile.** Use a disposable source checkout. The build intentionally does not silently change the BPF API to an assumed kernel version.

## 4. Load in terminal A

```bash
sudo ./crates/bpos-loader/target/release/bpos-loader bpf/build/scx_bpos.bpf.o
```

The Rust loader initializes/pins two maps and attaches the BPF `struct_ops` implementation. It prints kernel callback counters once per second. Stop with Ctrl+C to detach and unpin maps. If it crashes, inspect `/sys/fs/bpf/` for stale `bpos_stage_*` objects and remove them only after confirming the old scheduler is unloaded.

## 5. Run worker-only scheduling in terminal B

```bash
cargo build --release
sudo ./target/release/bpos-benchmark --sched-ext \
    --jobs 75 --phase-jobs 25 --rate 90 --capacity 8 \
    --worker-cpus 1,2 --generator-cpu 0 --delay-ms 1200
```

Use actual valid guest-visible vCPU IDs; these assume at least 3 available CPUs. If the host only gives you 2 vCPUs, omit these affinity flags and document the deviation.

Check that all three workers print a real Linux TID registration and that the loader's `enqueue_callbacks` and `running_callbacks` increment. The scheduler also emits a handful of `bpf_printk` messages from its **custom enqueue callback**:

```bash
sudo cat /sys/kernel/tracing/trace_pipe
```

If `/sys/kernel/tracing/trace_pipe` is absent, verify tracefs (`/sys/kernel/debug/tracing/trace_pipe` may be used). Also verify:

```bash
cat /sys/kernel/sched_ext/state
cat /sys/kernel/sched_ext/root/ops
```

**Screenshot for Nov 13:** capture the running scheduler, `state=enabled`, `ops=bpos`, and an incremented custom callback counter or callback trace line. An attach-only screenshot is not enough.

## 6. Optional live controller in terminal C

Start benchmark with a longer `--delay-ms 2500`, then run:

```bash
sudo ./target/release/bpos-controller --mode full --publish \
    --interval-ms 20 --max-seconds 20 --csv results/live_weights.csv
python3 scripts/profile.py results/live_weights.csv
```

No permission to the pin? Run under sudo (the Rust binaries were compiled as your user). The default controller mode is **dry-run**: omit `--publish` when no scheduler is loaded.

## Caveats

- Partial switching (`SCX_OPS_SWITCH_PARTIAL`) enrolls only explicit `SCHED_EXT` threads. Fair-class tasks have higher class precedence. This requires controlled affinity; positive weights are not absolute CPU reservations.
- No proactive wakeup preemption is implemented. Custom enqueue assigns **1 ms**; default paths can assign other slices, and actual execution can overrun the assigned slice. The November 30 trace measures both assigned slices and run durations.
- Task-local execution-time and effective-weight snapshots passed the verifier and live allocation checks on the recorded kernel.
- The current 32-byte weight slot uses `bpf_spin_lock` in BPF and `BPF_F_LOCK` for userspace updates/lookups. Epochs are identifiers. See the synchronization argument and observed stress results in [WEIGHT_PUBLICATION.md](WEIGHT_PUBLICATION.md).
- This is educational code, not a production CPU scheduler. `sched_ext` automatically falls back on errors, but faults can still harm latency while testing.
- Compare the stock v6.17 example: https://github.com/torvalds/linux/blob/v6.17/tools/sched_ext/scx_simple.bpf.c
