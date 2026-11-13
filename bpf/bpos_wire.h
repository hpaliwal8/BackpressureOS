/* SPDX-License-Identifier: GPL-2.0 */
#ifndef BPOS_WIRE_H
#define BPOS_WIRE_H
/* Stable on-wire layout. Match bpos-ipc::WeightVector and StageEntry. */
#define BPOS_STAGES 3
#define BPOS_WEIGHT_SCALE 3000U
#define BPOS_EQUAL_WEIGHT 1000U
#define BPOS_SLICE_NS 1000000ULL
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
#endif
