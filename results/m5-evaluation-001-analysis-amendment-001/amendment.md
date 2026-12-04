# Analysis amendment: corroborated nice worker exit

The original evaluation stopped after 110 successful integration checks. Trial `b06-queue_building-nice` completed all 2,880 request IDs and orderly benchmark/controller cleanup, but the original integration analyzer rejected stage A, epoch 1168, because its requested nice value was 1 and its actual value was absent. The original failed `integration.json`, passing finite-run receipt, campaign status, and all raw data remain unchanged in `../m5-evaluation-001/`.

This amendment changes only the interpretation of a narrowly corroborated lifecycle skip. It does not change the controller, benchmark, scheduler, workload, calibration constants, repetition count, or completion metric calculation. No trial was rerun or excluded. This analysis version was created after the original campaign started and after inspecting this validation failure; it must be disclosed as an amendment, rather than treated as the originally frozen method.

## Evidence for the stopped update

- Producer generation: `10453115143988`; stage A TID `22929`, start ticks `1045311`.
- Referenced healthy observation: `10476428151182` ns, count 2,879, compute state, one held item, zero queued items.
- Backend interval: `[10476434106013, 10476434144971]` ns, successful backend return; requested nice `1`, actual nice absent.
- Final computation: `10476431062806` ns, 3.043207 ms before update begin. Classification: `before_begin`.
- Immediately next producer observation: `10476448425259` ns, 14.280288 ms after update end, well within the existing 250 ms observation TTL. Same identity, CPU 1 and CFS policy 0; healthy, finished state 4/OS marker X, count 2,880, zero held and queued items.
- All 3 later frames retain that finished identity and final counters. Normal terminal acknowledgment and orderly exit are recorded.

The verified controller source makes a trusted active worker a registered nice member. In a successful apply, the path that leaves its actual nice value absent is the pre-write `alive()` check returning false; that branch deliberately skips `setpriority`. The source snapshot and compiled binary hashes match the original plan for every audited trial. Saved producer frames corroborate completion of the same worker, but do not provide its exact exit timestamp. The actual nice value remains null. This is recorded as **“exit corroborated; no readback measured”**, never as a successful setpriority or readback measurement.

## Narrow acceptance rule

The helper requires a successful healthy nice update on a fresh observation with valid requested nice, positive registered TID/start ticks, expected CFS policy and worker CPU, and no actual value. The referenced stage must still be active with either N−1 or N completed computations. The immediately following producer frame must be healthy and show the same generation and worker identity fully finished with N computations and no held/queued items. It must arrive by update end plus the existing TTL. The final computation must be no later than update end; events before begin and inside the update interval are classified separately. When the referenced count was N−1, the final sample must follow the prior observed state; when it was already N, the final sample must remain unchanged. Every later frame must retain finished state, identity, policy, CPU and final counters. The whole run must complete normally with terminal acknowledgment and orderly cleanup.

A missing value during active work, later final computation, wrong/reused identity, changed policy/CPU, late or unhealthy next frame, reactivated worker, nonempty final queue, invalid requested nice, backend failure, incomplete run, or missing terminal acknowledgment remains a failure. Existing readback mismatch checks are unchanged. The method deliberately does not infer an exact exit time or measured final priority.

## Uniform audit and preservation

The archived amended method was applied to **all 111 attempted trials**, in original plan order. All 111 pass supported integration checks under the amendment; exactly one status changes, the stopped trial above, with exactly one lifecycle-skip entry. BPF trials without kernel diagnostics retain their pre-existing limitation and are not upgraded to independent full kernel-consumption proof.

All 2595 original files have identical before/after SHA-256 hashes. Every amended analyzer input hash equals its original input hash; every complete completion-analysis object is identical to its original object. All binary manifests match the original plan, all runner manifests match its originally frozen sources, and 7511 archived source hashes were verified. No paired effects or performance benefits were computed or assessed in this audit. The remaining 519 planned trials are outside this audit.

The original analyzer hash is `0cabb5787783be0bc05cbb6c691b790b8f762eb4ec133accaf5cfd26431b5c11`. The amended analyzer hash is `047683c9f7faa4396098049deeb4ab04342c6f3f3d0ad91102db691acb625e07`. Machine-readable evidence is in [summary.json](summary.json), [original-input-sha256.json](original-input-sha256.json), and `analyses/<run-id>.json`; the exact amended method and its dependencies are copied into `method/`. Audit timestamps are 2026-11-30T11:07:26.038295+00:00 through 2026-11-30T11:07:33.487057+00:00.

Validation: 21 integration unit tests and all 85 analysis tests passed. The tests cover before/during-update final computation, final output wait, incomplete runs, missing acknowledgment, incorrect identity/CPU/policy, unhealthy or delayed immediate frames, later counter/state changes, and missing readbacks during active work. A first offline audit launch stopped on a missing copied Python dependency before reading trial data; `setup.log` records the fix. No workload was launched.

Reproduce into a new directory:

```sh
taskset -c 4 python3 results/m5-evaluation-001-analysis-amendment-001/reanalyze.py \
  --source results/m5-evaluation-001 --output /path/to/new-audit-directory
```
