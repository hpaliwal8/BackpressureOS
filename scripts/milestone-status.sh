#!/usr/bin/env bash
# Read live kernel state alongside the evidence from one milestone run.
set -euo pipefail
EVIDENCE="${1:?Usage: bash scripts/milestone-status.sh results/nov13/RUN}"
printf 'BackpressureOS - November 13 callback milestone\n'
date -u '+UTC: %Y-%m-%d %H:%M:%S'
printf 'Kernel: '; uname -r
printf 'Live sched_ext state: '; cat /sys/kernel/sched_ext/state
printf 'Live scheduler ops: '
if [[ -r /sys/kernel/sched_ext/root/ops ]]; then
  cat /sys/kernel/sched_ext/root/ops
else
  printf '(detached)\n'
fi
printf '\nWorker enrollment and completion:\n'
grep -E 'registered stage=|^completed=' "$EVIDENCE/benchmark.log" || true
printf '\nLatest loader counters:\n'
grep 'enqueue_callbacks=' "$EVIDENCE/loader.log" | tail -1 || true
printf '\nCustom enqueue trace (from this run):\n'
grep 'BackpressureOS enqueue callback' "$EVIDENCE/trace.log" | \
  sed 's/^.*bpf_trace_printk: //' | head -3 || true
