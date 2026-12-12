# Reproduce the BP-OS evaluation

Run the commands from the root of the BackpressureOS checkout. The experimental source was captured from the working tree. The archive contains all 28 repository source files named in the study freeze, including changes on top of Git commit `1b3c340e`. The four measured runtime binaries are archived separately. [Source archive](steps-confirmation/source.tar.gz) · [Source audit](source-audit.json) · [Frozen binaries](frozen-build.tar.gz) · [Experiment and analysis environment](freeze.json)

### Analyze the saved measurements

Use the recorded source and keep the study directory, including `evaluation/manifests` and `evaluation/runs`, together. Offline analysis needs Python and Matplotlib. The commands use the existing analysis environment on the study VM. For a fresh installation, install Python with `venv` and `ensurepip` support (`python3-venv` on Ubuntu). The study used Python 3.14.4 and Matplotlib 3.11.2. [Package versions](analysis-environment.json)

```bash
study="$PWD/results/vm-final-eval-20261211-tGsDKmev"
replay=$(mktemp -d)
py="$PWD/output/.eval-tools/analysis/bin/python"
if [ ! -x "$py" ]; then
  python3 -m venv "$replay/venv"
  py="$replay/venv/bin/python"
  "$py" -m pip install 'matplotlib==3.11.2'
fi
"$py" scripts/analyze_campaign.py --plan "$study/evaluation/plan.json" --output "$replay/analysis"
cmp "$study/evaluation/analysis/paired-effects.csv" "$replay/analysis/paired-effects.csv"
"$py" scripts/summarize_diagnostics.py --plan "$study/evaluation/plan.json" --analysis "$replay/analysis/analysis.json" --output "$replay/diagnostics"
"$py" scripts/plot_latency_distributions.py --plan "$study/evaluation/plan.json" --analysis "$replay/analysis/analysis.json" --output "$replay/latency"
```

The first command after the environment setup rechecks each run and resamples whole matched pairs using the recorded default seed and 20,000 draws. A successful `cmp` confirms that the numerical table is byte-for-byte identical. The diagnostics and latency plots use the same raw request and worker traces.

To recreate the two report tables from the verified study and compare their printed values, run the following.

```bash
python3 "$study/prepare_report_tables.py" --output "$replay/report-tables"
cmp "$study/report-source/paired-rows.tex" "$replay/report-tables/paired-rows.tex"
cmp "$study/report-source/diagnostic-rows.tex" "$replay/report-tables/diagnostic-rows.tex"
```

### Build the scheduler and run a workload

Use a fresh Git checkout with the captured sources overlaid on the recorded base. A reviewer who receives just `source.tar.gz` can also use the following commands in the directory containing that archive. The local commit lets the finite runner record provenance for the reviewer's copy. The original source identity is in the source audit.

```bash
source_copy=$(mktemp -d)
tar -xzf source.tar.gz -C "$source_copy"
git -C "$source_copy" init -q
git -C "$source_copy" add -A
git -C "$source_copy" -c user.name=Reproduction -c user.email=reproduction@localhost commit -qm 'Import the supplied BP-OS source snapshot'
cd "$source_copy"
```

On the ARM64 guest, make guest CPUs 0 and 1 available and use a kernel with `sched_ext` and BTF. The study ran on Linux `7.0.0-48-generic`. Install Rust, Clang with its BPF target, `bpftool`, libelf, libbpf and kernel build prerequisites. Set `LINUX_TREE` to a disposable matching Linux source tree containing `tools/sched_ext`. The following generates the same 1,500-request manifest used in the course demonstration. [Recorded tool versions and topology](steps-confirmation/environment.json) · [Kernel setup](../../docs/SCHED_EXT.md)

```bash
make check-kernel
make build bpf loader
mkdir -p results
example=$(mktemp -d "$PWD/results/reproduction-XXXXXXXX")
python3 scripts/workload_manifest.py --ops-per-ms 400000 --rate 100 --phase-seconds 5 --phases 3 --seed 506 --output "$example/manifest.csv"
sudo /usr/bin/python3 scripts/run_pipeline.py \
  --manifest "$example/manifest.csv" \
  --mode full --diagnostics --worker-cpu 1 --control-cpu 0 --output "$example/run"
python3 scripts/analyze_integration.py --run "$example/run" --output "$example/integration.json"
```

Check `passed`, `full_integration_verified`, `kernel_consumption_recorded` and the arrival and completion counts. The raw run records the scheduler state before and after attachment. The four archived binaries were reused and live-validated on the measurement kernel. Their hashes identify the build that produced these measurements. A fresh build or a new host can produce different timings.

### Repeat the experimental design

Run from a normal user terminal with administrator access for the finite BPF and nice runners. Use separate output directories and run the trials serially. Set `py` to the Python executable with Matplotlib from the first section. The following seed offset recreates the study’s workloads and randomized order. The calibration chooses the fixed controls, and the pilot chooses the held-out repetition count from fresh measurements.

```bash
experiment=$(mktemp -d "$PWD/results/repeat-XXXXXXXX")
offset=30000000
python3 scripts/prepare_campaign.py --role calibration --blocks 2 --seed-offset "$offset" --output "$experiment/calibration"
python3 scripts/run_campaign.py --plan "$experiment/calibration/plan.json"
python3 scripts/select_calibration.py --plan "$experiment/calibration/plan.json" --output "$experiment/constants.json"
python3 scripts/prepare_campaign.py --role pilot --blocks 3 --seed-offset "$offset" --constants "$experiment/constants.json" --output "$experiment/pilot"
python3 scripts/run_campaign.py --plan "$experiment/pilot/plan.json"
python3 scripts/plan_repetitions.py --plan "$experiment/pilot/plan.json" --output "$experiment/repetitions.json"
blocks=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["blocks_per_regime"])' "$experiment/repetitions.json")
python3 scripts/prepare_campaign.py --role evaluation --blocks "$blocks" --seed-offset "$offset" --constants "$experiment/constants.json" --output "$experiment/evaluation"
python3 scripts/run_campaign.py --plan "$experiment/evaluation/plan.json"
"$py" scripts/analyze_campaign.py --plan "$experiment/evaluation/plan.json" --output "$experiment/analysis"
```

The saved study includes its calibration selection, pilot sizing decision, launch order, completion receipts and raw outputs. The finite runners check workload identity and cleanup. Guest CPU affinity is recorded. The VirtualBox host CPU cap and load were unavailable. [Calibration](calibration/selected-constants.md) · [Pilot](pilot/repetition-plan.json) · [Frozen held-out plan](evaluation/plan.json)
