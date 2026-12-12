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

/* Resolve kernel enums through BTF. The Rust loader does not initialize the
 * optional scx C skeleton's enum globals. */
#undef SCX_ENQ_LAST
#undef SCX_DSQ_LOCAL
#undef SCX_TASK_QUEUED

char LICENSE[] SEC("license") = "GPL";
UEI_DEFINE(uei);
#define BPOS_DSQ 0
static u64 vtime_now;

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __type(key, u32);
    __type(value, u64);
    /* enqueue, running, dispatch, moved, stopping, event drops,
     * storage failures, running without custom enqueue, in-place renewals */
    __uint(max_entries, 9);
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
    __type(value, struct bpos_weight_state);
    __uint(max_entries, 1);
} stage_weights SEC(".maps");
struct {
    __uint(type, BPF_MAP_TYPE_RINGBUF);
    __uint(max_entries, 1 << 22);
} run_events SEC(".maps");
/* Validation instrumentation is opt-in through a one-entry config map. */
struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __type(key, u32);
    __type(value, u32);
    __uint(max_entries, 1);
} diagnostics SEC(".maps");
struct run_info {
    struct bpos_run_event event;
    u32 queued;
    u32 blocked;
};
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
static __always_inline void snapshot_weight(struct task_struct *p,
                                            struct bpos_run_event *event)
{
    u32 tid = BPF_CORE_READ(p, pid), zero = 0;
    struct bpos_stage_entry *e = bpf_map_lookup_elem(&stage_by_tid, &tid);
    struct bpos_weight_state *state = bpf_map_lookup_elem(&stage_weights, &zero);
    struct bpos_weight_vector v = {};
    u32 present = 0;
    event->tid = tid;
    event->stage = BPOS_STAGES;
    event->effective_weight = BPOS_EQUAL_WEIGHT;
    event->read_begin_ns = bpf_ktime_get_ns();
    if (state) {
        /* Same lock as BPF_MAP_UPDATE_ELEM(BPF_F_LOCK). No helpers in here.
         * The array element is never deleted/replaced. Copy the whole tuple
         * once; all validation and charging use only this local snapshot. */
        bpf_spin_lock(&state->lock);
        present = state->present;
        v = state->value;
        bpf_spin_unlock(&state->lock);
    }
    event->publication = v;
    event->present = present;
    u64 now = bpf_ktime_get_ns();
    event->read_ns = now;
    if (!e) { event->reason = BPOS_NO_STAGE; return; }
    /* A map value can change across helper calls. Keep one checked index. */
    u32 stage = READ_ONCE(e->stage);
    event->stage = stage;
    if (stage >= BPOS_STAGES) { event->reason = BPOS_BAD_STAGE; return; }
    if (!present) { event->reason = BPOS_NO_PUBLICATION; return; }
    if (!v.updated_mono_ns) { event->reason = BPOS_ZERO_TIME; return; }
    if (now < v.updated_mono_ns) { event->reason = BPOS_FUTURE; return; }
    if (now - v.updated_mono_ns > BPOS_PUBLICATION_TTL_NS) {
        event->reason = BPOS_STALE; return;
    }
    /* Reject the entire vector, so all stages use the same fallback policy. */
    if (v.stage[0] < 150 || v.stage[0] > 2700 ||
        v.stage[1] < 150 || v.stage[1] > 2700 ||
        v.stage[2] < 150 || v.stage[2] > 2700 ||
        v.stage[0] + v.stage[1] + v.stage[2] != BPOS_WEIGHT_SCALE) {
        event->reason = BPOS_BAD_WEIGHT; return;
    }
    event->effective_weight = v.stage[stage];
    event->reason = BPOS_VALID;
}
void BPF_STRUCT_OPS(bpos_enqueue, struct task_struct *p, u64 flags)
{
    u64 count = bump(0);
    if (count < 5)
        bpf_printk("BackpressureOS enqueue callback tid=%u", BPF_CORE_READ(p, pid));
    struct run_info *r = bpf_task_storage_get(&running_info, p, 0,
                                              BPF_LOCAL_STORAGE_GET_F_CREATE);
    if (r) r->queued = 1;
    else bump(6);
    if (flags & bpf_core_enum_value(enum scx_enq_flags, SCX_ENQ_LAST)) {
        /* Fallback when dispatch could neither renew prev nor move a waiter. */
        scx_bpf_dsq_insert(p, bpf_core_enum_value(enum scx_dsq_id_flags, SCX_DSQ_LOCAL),
                           BPOS_SLICE_NS, flags);
        return;
    }
    u64 v = p->scx.dsq_vtime;
    if (time_before(v, vtime_now - BPOS_SLICE_NS))
        v = vtime_now - BPOS_SLICE_NS;
    scx_bpf_dsq_insert_vtime(p, BPOS_DSQ, BPOS_SLICE_NS, v, flags);
}
static __always_inline u64 service_charge(u64 ran, u32 weight)
{
    if (ran <= ~0ULL / BPOS_EQUAL_WEIGHT)
        return ran * BPOS_EQUAL_WEIGHT / weight;
    return ran / weight * BPOS_EQUAL_WEIGHT +
           ran % weight * BPOS_EQUAL_WEIGHT / weight;
}

static __always_inline void start_interval(struct task_struct *p, struct run_info *r,
                                            u64 exec_start)
{
    /* On a blocking dequeue Linux reports stopping before put_prev's final
     * update_curr_scx(). Recover any later CPU increment on resumption using
     * the prior interval's weight. Preserve the wakeup vtime clamp. */
    r->event.resume_vtime_before = p->scx.dsq_vtime;
    r->event.resume_cpu_ns = 0;
    if (r->blocked && exec_start > r->event.exec_stop_ns) {
        u64 tail = exec_start - r->event.exec_stop_ns;
        scx_bpf_task_set_dsq_vtime(p, r->event.resume_vtime_before +
                                   service_charge(tail, r->event.effective_weight));
        r->event.resume_cpu_ns = tail;
    }
    r->blocked = 0;
    if (time_before(vtime_now, p->scx.dsq_vtime))
        vtime_now = p->scx.dsq_vtime;
    r->event.exec_start_ns = exec_start;
    snapshot_weight(p, &r->event);
    r->event.start_ns = bpf_ktime_get_ns();
    r->event.cpu = bpf_get_smp_processor_id();
    r->event.slice_ns = p->scx.slice;
}
static __always_inline void finish_interval(struct task_struct *p, struct run_info *r,
                                             u64 exec_stop, u64 next_vtime,
                                             bool runnable, bool renewed)
{
    u64 before = p->scx.dsq_vtime;
    scx_bpf_task_set_dsq_vtime(p, next_vtime);
    r->event.exec_stop_ns = exec_stop;
    r->blocked = !runnable;
    u32 zero = 0;
    u32 *enabled = bpf_map_lookup_elem(&diagnostics, &zero);
    if (enabled && *enabled) {
        r->event.stop_ns = bpf_ktime_get_ns();
        r->event.vtime_before = before;
        r->event.vtime_after = READ_ONCE(p->scx.dsq_vtime);
        r->event.remaining_slice_ns = p->scx.slice;
        r->event.runnable = runnable;
        r->event.renewed = renewed;
        if (bpf_ringbuf_output(&run_events, &r->event, sizeof(r->event), 0)) bump(5);
    }
    r->event.start_ns = 0;
}
void BPF_STRUCT_OPS(bpos_dispatch, s32 cpu, struct task_struct *prev)
{
    bump(2);
    if (prev && (prev->scx.flags & bpf_core_enum_value(enum scx_ent_flags, SCX_TASK_QUEUED))) {
        struct run_info *r = bpf_task_storage_get(&running_info, prev, 0, 0);
        if (r && r->event.start_ns) {
            u64 exec = prev->se.sum_exec_runtime;
            u64 projected = prev->scx.dsq_vtime +
                service_charge(exec - r->event.exec_start_ns, r->event.effective_weight);
            struct task_struct *first = scx_bpf_dsq_peek(BPOS_DSQ);
            if (!first || time_before(projected, READ_ONCE(first->scx.dsq_vtime))) {
                /* Linux keeps prev on CPU. Split the charge at one execution
                 * counter reading so a new weight or expiry takes effect. */
                finish_interval(prev, r, exec, projected, true, true);
                scx_bpf_task_set_slice(prev, BPOS_SLICE_NS);
                start_interval(prev, r, exec);
                bump(8);
                return;
            }
        }
    }
    if (scx_bpf_dsq_move_to_local(BPOS_DSQ)) bump(3);
}
void BPF_STRUCT_OPS(bpos_running, struct task_struct *p)
{
    bump(1);
    /* Direct dispatch to an idle CPU can carry the kernel's default slice. */
    if (p->scx.slice > BPOS_SLICE_NS)
        scx_bpf_task_set_slice(p, BPOS_SLICE_NS);
    struct run_info *r = bpf_task_storage_get(&running_info, p, 0,
                                               BPF_LOCAL_STORAGE_GET_F_CREATE);
    if (r) {
        r->event.custom_enqueue = r->queued;
        r->queued = 0;
        if (!r->event.custom_enqueue) bump(7);
        start_interval(p, r, p->se.sum_exec_runtime);
    } else bump(6);
}
void BPF_STRUCT_OPS(bpos_stopping, struct task_struct *p, bool runnable)
{
    struct run_info *r = bpf_task_storage_get(&running_info, p, 0, 0);
    bump(4);
    if (!r || !r->event.start_ns) return;
    u64 exec = p->se.sum_exec_runtime;
    u64 charge = service_charge(exec - r->event.exec_start_ns, r->event.effective_weight);
    finish_interval(p, r, exec, p->scx.dsq_vtime + charge, runnable, false);
}
void BPF_STRUCT_OPS(bpos_enable, struct task_struct *p)
{
    struct run_info *r = bpf_task_storage_get(&running_info, p, 0, 0);
    if (r) r->blocked = 0; /* CPU used outside this enrollment has no BP-OS charge. */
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
    .flags = SCX_OPS_SWITCH_PARTIAL | SCX_OPS_ENQ_LAST,
    .name = "bpos");
