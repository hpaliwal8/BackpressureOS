 # BackpressureOS — Rust userspace + C/eBPF scheduler

**Stony Brook University · CSE 506 · Fall 2026**

A research prototype studying whether adaptive CPU allocation improves progress in **lossless, three-stage pipelines** with moving processing costs. Uses a **Rust benchmark and feedback controller** plus a **C/eBPF `sched_ext` CPU scheduler**, loaded by a small **Rust `libbpf-rs` program**.

> **Status — November 13 callback milestone verified; research experiments pending.** The Rust workspace, stock scheduler, and custom C/eBPF scheduler were built and run on ARM64 Ubuntu kernel `7.0.0-43-generic`. All 9 unit tests passed; three workers enrolled in `SCHED_EXT`, custom callbacks executed, and the loader detached cleanly. The code derives from Linux v6.17's `scx_simple` and uses Linux 7.0's task-vtime setter. Performance improvement and live weight response remain unverified. See [`docs/VALIDATION.md`](docs/VALIDATION.md) for logs and the actual VM screenshot.

## Download, open, and run in VS Code

1. Unzip the packet.
2. In VS Code, open **`BackpressureOS.code-workspace`** or this folder.
3. For kernel experiments, connect VS Code to your **ARM64 Linux VirtualBox VM via Remote SSH**. A macOS shell cannot execute Linux `sched_ext` programs.
4. Install stable Rust and Linux build tools (see [`docs/SCHED_EXT.md`](docs/SCHED_EXT.md)).
5. In the VM:

```bash
cargo build --release --workspace
cargo test --workspace
make smoke
make check-kernel
```

`make smoke` starts the Rust benchmark and policy controller **without eBPF loaded**, then analyzes a finite request trace. Expect `results/smoke_requests.csv` and `results/smoke_weights.csv`, plus logs. BPF kernel setup is separate.

## Directory map

```text
BackpressureOS_Rust_C_eBPF/
├── Cargo.toml                   # Rust workspace (4 dependency-free crates)
├── crates/
│   ├── bpos-ipc/                # Shared-memory ABI, Linux syscall interfaces
│   ├── bpos-policy/             # H1/H2 policy, Rust unit tests
│   ├── bpos-benchmark/          # 3-stage worker pipeline, blocking queues, CSV
│   ├── bpos-controller/         # 20ms controller, BPF map publisher and trace
│   └── bpos-loader/             # separate Cargo project (libbpf-rs, root only)
├── bpf/
│   ├── scx_bpos.bpf.c           # Actual sched_ext dispatch callbacks (C/eBPF)
│   └── bpos_wire.h             # C mirror of Rust map ABI
├── scripts/                     # VM checks, kernel build, smoke, stats
├── docs/                        # Milestones, research protocol, kernel runbook
├── .vscode/                     # Tasks, extensions, debug launch
└── BackpressureOS.code-workspace
```

### Component responsibilities

| Language | Executable/crate | Job | Current status |
|---|---|---|---|
| Rust | `bpos-benchmark` | Deterministic open-loop arrivals, bounded queues, CPU work, per-request CSV | Build, smoke, and 75-request SCHED_EXT run verified |
| Rust | `bpos-policy` | Cost estimate, smoothing, H1/H2 weight math | Seven policy unit tests passed; performance hypotheses pending |
| Rust | `bpos-controller` | Reads shared memory, computes weights, optional single BPF-map update each tick; logs update microseconds | Dry-run verified; live map publishing pending |
| Rust | `bpos-ipc` | Versioned shared-memory snapshot, `BPF_OBJ_GET`/map update, thread enrollment | ABI tests, telemetry, and worker enrollment verified in VM |
| C/eBPF | `scx_bpos.bpf.c` | Weighted virtual-time scheduling, `SCHED_EXT` workers only, 1ms slices, callbacks | Verifier/load/custom callbacks verified; weight response pending |
| Rust | `bpos-loader` | Load/attach struct_ops via libbpf-rs, pin maps, callback counts | Build, attach, counters, and clean detach verified |

The separate loader Cargo manifest keeps the **four-crate userspace workspace free of external dependencies**, so `cargo build --workspace` does not require libbpf. The loader fetches `libbpf-rs = 0.27.2` and `ctrlc` when built explicitly.

## H1–H3 and proposed policy

- **H1 — adaptation:** dynamically measured stage CPU costs vs well-calibrated static scheduling weights.
- **H2 — live queue feedback:** cost-plus-queue correction vs cost-only and cost-plus-a **frozen downstream preference**. Queue feedback must add value above static bias.
- **H3 — custom scheduler:** same Rust controller via `sched_ext` vs Linux `nice`; **H3 is not implemented** in this packet.
- **Optional H4:** compare userspace vs kernel-resident controller **only if** the cost of shared-memory telemetry and 50/s map writes makes that worthwhile.

For stage `i`:

```text
x[i]       = (queued[i] + held[i])/(capacity+1)
correction = clamp(1+x[i]-x[i+1], 0.5, 2.0), x[3]=0
score[i]  = measured_compute_cost[i] * correction[i]
target[i] = 0.05 + 0.85*score[i]/sum(score)
```

Estimate computation cost and smooth applied weights using **separate 100ms exponential time constants**, use actual elapsed time, and quantize the three stage weights to a total of 3000. The BPF scheduler snapshots the effective weight when a worker begins running and charges observed run time to virtual time when it stops.

The controller does not read the benchmark's configured per-request processing costs. The benchmark publishes measured CPU consumption before blocking on its output queue.

## The November 13 callback milestone

See **[`docs/SCHED_EXT.md`](docs/SCHED_EXT.md)**. In the VM:

```bash
# First validate a stock scx_simple against a compatible kernel tree.
export LINUX_TREE="$HOME/linux"  # checkout containing matching tools/sched_ext
make bpf
make loader
sudo ./crates/bpos-loader/target/release/bpos-loader bpf/build/scx_bpos.bpf.o
```

In another terminal (assuming available guest vCPUs 0,1,2):

```bash
sudo ./target/release/bpos-benchmark --sched-ext --worker-cpus 1,2 \
  --generator-cpu 0 --jobs 90 --phase-jobs 30 --rate 90 --delay-ms 1200
```

Take evidence of **your custom callback executing** (`enqueue_callbacks > 0` or a line from `trace_pipe`) alongside `/sys/kernel/sched_ext/state=enabled` and `/sys/kernel/sched_ext/root/ops=bpos`.

## Full controller flow

Dry-run without a kernel scheduler:

```bash
./target/release/bpos-benchmark --jobs 300 --rate 120 --phase-jobs 100 --delay-ms 2000 &
./target/release/bpos-controller --mode full --max-seconds 30 --csv results/weights.csv
wait
python3 scripts/analyze.py results/requests.csv --phase-jobs 100
```

With the scheduler loaded, start the benchmark with `--sched-ext` and run the controller with `--publish` to write one `{epoch,weights,timestamp}` map value every 20ms. Do not use `--publish` until the map has been pinned by the loader.

Other dry-run policy modes: `--mode equal`, `--mode cost`, `--mode frozen --frozen 1,1,1.5`, or `--mode full`. These are **calculations only** until coupled with an actual scheduler/nice adapter.

## The professor's key grading requirement

Running unmodified `scx_simple` is insufficient. Our modification must produce its own callback trace and own measurable scheduling behavior. A successfully attached `struct_ops` map alone is not proof of scheduling improvement. Record at least one relevant baseline; present reproducible results and limitations.

**Do not present the scaffold as finished experimental evidence.** Userspace smoke tests establish logic/telemetry paths; the actual schedule decisions and fair-class interactions must be measured in the VM. Also do not infer that higher weights guarantee CPU entitlement, particularly with partial class switching.

## Attribution and safety

- `bpf/scx_bpos.bpf.c` is a modified educational derivative of Linux v6.17 `scx_simple.bpf.c` (Meta Platforms / Tejun Heo / David Vernet), GPL-2.0. Source: https://github.com/torvalds/linux/blob/v6.17/tools/sched_ext/scx_simple.bpf.c
- Rust userspace scaffolding is MIT-licensed. See `LICENSE-USERSPACE`.
- Acknowledge AI-assisted development as required by the course and independently verify behavior and measurements.
- Run kernel scheduler experiments **only inside the VM first**, with a recoverable snapshot. The Linux kernel's scheduler watchdog can revert errors, but runtime stalls are still possible.
