#!/usr/bin/env bash
set -euo pipefail
# Build prerequisites explicitly, outside any frozen campaign: make build bpf loader.
# The Linux runner records all component hashes, including weight-probe, loader
# and BPF, even though this smoke never attaches a scheduler. No implicit build.
smoke_root="$(cd "$(dirname "$0")/.." && pwd)"
cd "$smoke_root"
if [[ "$(uname -s)" != Linux || "$EUID" -eq 0 ]]; then
  printf 'Run this finite Linux smoke as the ordinary user, without sudo.\n' >&2
  exit 2
fi
smoke_missing=0
for smoke_artifact in \
  target/release/bpos-benchmark \
  target/release/bpos-controller \
  target/release/weight-probe \
  crates/bpos-loader/target/release/bpos-loader \
  bpf/build/scx_bpos.bpf.o; do
  if [[ ! -f "$smoke_artifact" ]]; then
    printf 'Missing required evidence/build artifact: %s\n' "$smoke_artifact" >&2
    smoke_missing=1
  fi
done
if [[ "$smoke_missing" -ne 0 ]]; then
  printf 'After experiments are quiescent, set LINUX_TREE and run: make build bpf loader\n' >&2
  printf 'See docs/REPRODUCE.md. No build or workload was started.\n' >&2
  exit 2
fi
mkdir -p results/smoke
smoke_output="$(mktemp -d "$smoke_root/results/smoke/run-$(date -u +%Y%m%dT%H%M%SZ)-XXXXXX")"
smoke_manifest="$smoke_output/workload.csv"
printf 'Finite Linux smoke; preserving all artifacts in %s\n' "$smoke_output"
/usr/bin/python3 "$smoke_root/scripts/workload_manifest.py" \
  --output "$smoke_manifest" --ops-per-ms 400000 --rate 20 \
  --phase-seconds 1.5 --phases 3 --seed 506 --jitter-fraction 0 \
  > "$smoke_output/manifest-generation.log"
# Foreground execution delegates timeout and cleanup to the existing runner.
# Its shared experiment lock and scheduler preflight prevent active overlap.
/usr/bin/python3 "$smoke_root/scripts/run_pipeline.py" \
  --manifest "$smoke_manifest" --output "$smoke_output/run" --mode linux \
  --capacity 8 --worker-cpu 1 --control-cpu 0 --timeout 30
/usr/bin/python3 "$smoke_root/scripts/analyze_integration.py" \
  --run "$smoke_output/run" --output "$smoke_output/integration.json"
printf '\nLinux smoke completed; inspect %s/run/verification.json and %s/integration.json\n' \
  "$smoke_output" "$smoke_output"
