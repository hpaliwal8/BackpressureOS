#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
: "${LINUX_TREE:?Set LINUX_TREE to a Linux source checkout whose tools/sched_ext matches the running guest kernel.}"
SCX="$(cd "$LINUX_TREE/tools/sched_ext" && pwd -P)"
if [[ ! -f "$SCX/Makefile" || ! -e "$SCX/include/scx/common.bpf.h" ]]; then
  echo "Invalid sched_ext tools path: $SCX" >&2; exit 2
fi
if ! command -v bpftool >/dev/null || ! command -v clang >/dev/null; then
  echo 'Need Clang (BPF backend) and bpftool installed in the Linux VM.' >&2; exit 2
fi
mkdir -p "$ROOT/bpf/build"
# No Makefile edits. Copies only 2 new names into a disposable kernel checkout.
for file in scx_bpos.bpf.c; do
  cp "$ROOT/bpf/$file" "$SCX/$file"
done
cp "$ROOT/bpf/bpos_wire.h" "$SCX/bpos_wire.h"
OBJ="$SCX/build/obj/sched_ext/scx_bpos.bpf.o"
make -C "$SCX" -j "${BPOS_BUILD_JOBS:-2}" LLVM=1 \
  BPFTOOL="${BPFTOOL:-$(command -v bpftool)}" "$OBJ"
# Mimic the three link passes used by Linux's tools/sched_ext skeleton rule.
IN="$OBJ"
for pass in 1 2 3; do
  OUT="$ROOT/bpf/build/link${pass}.bpf.o"
  bpftool gen object "$OUT" "$IN"
  IN="$OUT"
done
cp "$IN" "$ROOT/bpf/build/scx_bpos.bpf.o"
echo "Built: $ROOT/bpf/build/scx_bpos.bpf.o"
echo 'Next: make loader && sudo ./crates/bpos-loader/target/release/bpos-loader'
