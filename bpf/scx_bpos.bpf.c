/* SPDX-License-Identifier: GPL-2.0 */
/*
 * BackpressureOS sched_ext prototype, based on Linux v6.17 scx_simple.bpf.c.
 * Original scx_simple: Meta Platforms, Tejun Heo, David Vernet.
 * Modified: worker-only switching, 1ms slices, stage-weight map,
 * explicit runtime/weight snapshots, callback counters.
 * Uses Linux 7.0's task-vtime setter; compile against a matching kernel tree.
 */
#include <scx/common.bpf.h>
#include <bpf/bpf_core_read.h>
#include "bpos_wire.h"

char LICENSE[] SEC("license") = "GPL";
UEI_DEFINE(uei);
#define BPOS_DSQ 0
static u64 vtime_now;

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __type(key, u32);
    __type(value, u64);
    __uint(max_entries, 2); /* enqueue=0, running=1 */
} counters SEC(".maps");
struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __type(key, u32);
    __type(value, struct bpos_stage_entry);
    __uint(max_entries, 1024);
} stage_by_tid SEC(".maps");
struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __type(key, u32);
    __type(value, struct bpos_weight_vector);
    __uint(max_entries, 1);
} stage_weights SEC(".maps");
struct run_info { u64 start_ns; u32 charged_weight; u32 reserved; };
struct {
    __uint(type, BPF_MAP_TYPE_TASK_STORAGE);
    __type(key, int);
    __type(value, struct run_info);
    __uint(map_flags, BPF_F_NO_PREALLOC);
} running_info SEC(".maps");

static __always_inline u64 bump(u32 index)
{
    u64 *p = bpf_map_lookup_elem(&counters, &index);
    if (!p) return 0;
    return __sync_fetch_and_add(p, 1);
}
static __always_inline u32 weight_of(struct task_struct *p)
{
    u32 tid = BPF_CORE_READ(p, pid), zero = 0;
    struct bpos_stage_entry *e = bpf_map_lookup_elem(&stage_by_tid, &tid);
    struct bpos_weight_vector *v = bpf_map_lookup_elem(&stage_weights, &zero);
    if (!e || !v) return BPOS_EQUAL_WEIGHT;
    /* A map value can change across helper calls. Keep one checked index. */
    u32 stage = READ_ONCE(e->stage);
    if (stage >= BPOS_STAGES) return BPOS_EQUAL_WEIGHT;
    u64 now = bpf_ktime_get_ns();
    if (!v->updated_mono_ns || now < v->updated_mono_ns ||
        now - v->updated_mono_ns > 250000000ULL) return BPOS_EQUAL_WEIGHT;
    u32 w = v->stage[stage];
    return (w >= 150 && w <= 2700) ? w : BPOS_EQUAL_WEIGHT;
}
void BPF_STRUCT_OPS(bpos_enqueue, struct task_struct *p, u64 flags)
{
    u64 count = bump(0);
    if (count < 5)
        bpf_printk("BackpressureOS enqueue callback tid=%u", BPF_CORE_READ(p, pid));
    u64 v = p->scx.dsq_vtime;
    if (time_before(v, vtime_now - BPOS_SLICE_NS))
        v = vtime_now - BPOS_SLICE_NS;
    scx_bpf_dsq_insert_vtime(p, BPOS_DSQ, BPOS_SLICE_NS, v, flags);
}
void BPF_STRUCT_OPS(bpos_dispatch, s32 cpu, struct task_struct *prev)
{
    scx_bpf_dsq_move_to_local(BPOS_DSQ);
}
void BPF_STRUCT_OPS(bpos_running, struct task_struct *p)
{
    bump(1);
    if (time_before(vtime_now, p->scx.dsq_vtime))
        vtime_now = p->scx.dsq_vtime;
    struct run_info *r = bpf_task_storage_get(&running_info, p, 0,
                                               BPF_LOCAL_STORAGE_GET_F_CREATE);
    if (r) {
        r->start_ns = bpf_ktime_get_ns();
        r->charged_weight = weight_of(p);
    }
}
void BPF_STRUCT_OPS(bpos_stopping, struct task_struct *p, bool runnable)
{
    struct run_info *r = bpf_task_storage_get(&running_info, p, 0, 0);
    if (!r || !r->start_ns) return;
    u64 now = bpf_ktime_get_ns();
    u64 ran = now > r->start_ns ? now - r->start_ns : 0;
    /* One run should be short; cap pathological intervals to bound arithmetic. */
    if (ran > 1000000000ULL) ran = 1000000000ULL;
    u32 weight = r->charged_weight ? r->charged_weight : BPOS_EQUAL_WEIGHT;
    scx_bpf_task_set_dsq_vtime(p, p->scx.dsq_vtime + ran * BPOS_EQUAL_WEIGHT / weight);
    r->start_ns = 0;
}
void BPF_STRUCT_OPS(bpos_enable, struct task_struct *p)
{
    scx_bpf_task_set_dsq_vtime(p, vtime_now);
}
s32 BPF_STRUCT_OPS_SLEEPABLE(bpos_init)
{
    return scx_bpf_create_dsq(BPOS_DSQ, -1);
}
void BPF_STRUCT_OPS(bpos_exit, struct scx_exit_info *ei)
{
    UEI_RECORD(uei, ei);
}
SCX_OPS_DEFINE(bpos_ops,
    .enqueue = (void *)bpos_enqueue,
    .dispatch = (void *)bpos_dispatch,
    .running = (void *)bpos_running,
    .stopping = (void *)bpos_stopping,
    .enable = (void *)bpos_enable,
    .init = (void *)bpos_init,
    .exit = (void *)bpos_exit,
    .flags = SCX_OPS_SWITCH_PARTIAL,
    .name = "bpos");
