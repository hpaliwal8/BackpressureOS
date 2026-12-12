/* SPDX-License-Identifier: GPL-2.0 */
#ifndef BPOS_WIRE_H
#define BPOS_WIRE_H
/* Stable on-wire layout. Match bpos-ipc::WeightVector and StageEntry. */
#define BPOS_STAGES 3
#define BPOS_WEIGHT_SCALE 3000U
#define BPOS_EQUAL_WEIGHT 1000U
#define BPOS_SLICE_NS 1000000ULL
#define BPOS_PUBLICATION_TTL_NS 250000000ULL
#define BPOS_MAP_WEIGHTS "/sys/fs/bpf/bpos_stage_weights"
#define BPOS_MAP_TASKS   "/sys/fs/bpf/bpos_stage_tids"
struct bpos_weight_vector {
    __u32 epoch;
    __u32 stage[BPOS_STAGES];
    __u64 updated_mono_ns;
};
struct bpos_stage_entry {
    __u32 stage;
    __u32 reserved;
};
/* The lock is a BTF-recognized top-level field. Userspace MUST use BPF_F_LOCK.
 * Do not copy/update this map through an ordinary unlocked map update. */
struct bpos_weight_state {
    struct bpf_spin_lock lock;
    __u32 present;
    struct bpos_weight_vector value;
};
enum bpos_weight_reason {
    BPOS_VALID = 0,
    BPOS_NO_STAGE = 1,
    BPOS_BAD_STAGE = 2,
    BPOS_NO_PUBLICATION = 3,
    BPOS_ZERO_TIME = 4,
    BPOS_FUTURE = 5,
    BPOS_STALE = 6,
    BPOS_BAD_WEIGHT = 7,
};
/* One event per accounted interval, ending in a stop or an in-place renewal. */
struct bpos_run_event {
    __u64 read_begin_ns;
    __u64 read_ns;
    __u64 start_ns;
    __u64 stop_ns;
    __u64 slice_ns;
    __u64 remaining_slice_ns;
    struct bpos_weight_vector publication;
    __u32 tid;
    __u32 stage;
    __u32 cpu;
    __u32 effective_weight;
    __u32 reason;
    __u32 custom_enqueue;
    __u32 runnable;
    __u32 present;
    __u64 exec_start_ns;
    __u64 exec_stop_ns;
    __u64 vtime_before;
    __u64 vtime_after;
    __u64 renewed;
    __u64 resume_cpu_ns;
    __u64 resume_vtime_before;
};
_Static_assert(sizeof(struct bpos_weight_vector) == 24, "weight vector ABI");
_Static_assert(sizeof(struct bpos_weight_state) == 32, "weight state ABI");
_Static_assert(sizeof(struct bpos_run_event) == 160, "run event ABI");
#endif
