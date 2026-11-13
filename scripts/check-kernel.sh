#!/usr/bin/env bash
set -euo pipefail
printf 'Kernel: '; uname -r
printf 'Architecture: '; uname -m
printf 'vCPUs: '; nproc
if [[ -e /sys/kernel/btf/vmlinux ]]; then echo 'BTF: present'; else echo 'BTF: MISSING'; fi
if [[ -d /sys/kernel/sched_ext ]]; then
  echo 'sched_ext sysfs: present'
  echo -n 'state: '; cat /sys/kernel/sched_ext/state 2>/dev/null || true
  printf 'ops: '
  if [[ -r /sys/kernel/sched_ext/root/ops ]]; then
    cat /sys/kernel/sched_ext/root/ops
  else
    printf '(none)\n'
  fi
else echo 'sched_ext sysfs: MISSING'; fi
if [[ -f /boot/config-$(uname -r) ]]; then
  grep -E 'CONFIG_(SCHED_CLASS_EXT|DEBUG_INFO_BTF|BPF_SYSCALL)=' "/boot/config-$(uname -r)" || true
elif [[ -e /proc/config.gz ]]; then
  zcat /proc/config.gz | grep -E 'CONFIG_(SCHED_CLASS_EXT|DEBUG_INFO_BTF|BPF_SYSCALL)=' || true
else echo 'Kernel configuration file not found; validate CONFIG_SCHED_CLASS_EXT manually.'; fi
if [[ -d /sys/fs/bpf ]]; then
  if mountpoint -q /sys/fs/bpf; then echo 'bpffs: mounted'; else echo 'bpffs: not mounted; run sudo mount -t bpf bpf /sys/fs/bpf'; fi
fi
for app in cargo rustc clang bpftool make python3; do
  if command -v "$app" >/dev/null; then echo "$app: $(command -v "$app")"; else echo "$app: MISSING"; fi
done
echo 'NOTE: sched_ext APIs are kernel-version-sensitive. A matching tools/sched_ext tree is required for the BPF starter.'
