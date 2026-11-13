#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p results
cargo build --release --workspace
./target/release/bpos-benchmark --jobs 75 --phase-jobs 25 --capacity 8 --rate 90 --delay-ms 1200 --csv results/smoke_requests.csv > results/smoke_benchmark.log 2>&1 &
BENCH=$!
trap 'kill "$BENCH" 2>/dev/null || true' EXIT
./target/release/bpos-controller --mode full --max-seconds 15 --csv results/smoke_weights.csv > results/smoke_controller.log 2>&1
wait "$BENCH"
trap - EXIT
python3 scripts/analyze.py results/smoke_requests.csv --phase-jobs 25
printf '\nDry-run complete. CSV: results/smoke_requests.csv and results/smoke_weights.csv\n'
cat results/smoke_benchmark.log
