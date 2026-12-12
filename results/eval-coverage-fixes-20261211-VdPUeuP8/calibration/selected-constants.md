# Frozen calibration selection

Selected static weights `1000,1000,1000` and frozen multipliers `1,1,1.25`.

All 48 planned calibration runs passed their preserved run and integration checks,
covering 2 blocks and 3 regimes. The plan hash is `ebebdbd4666ec722924e2f91490207f3e0c8900c8ddba838ea81f8e538cf02aa`.

Each run scored C->A, A->B, B->C in order.

For each family, minimize arithmetic mean of per-block per-regime primary area divided by the same-block reference (static-0 or frozen-0); equal weight per regime/block; tie by candidate index. No held-out inputs.

The table reports the arithmetic mean of within-block/regime ratios.
Lower is preferred. Exact integer-derived fractions determine ordering and ties; displayed
decimals are descriptive. Static and frozen families use their own index-zero reference.

| Family | Candidate | Constant | Mean reference ratio | Selected |
|---|---:|---|---:|---|
| static | 0 | `1000,1000,1000` | 1.000000000 | yes |
| static | 1 | `750,1000,1250` | 1.795637775 |  |
| static | 2 | `600,900,1500` | 2.024648865 |  |
| static | 3 | `1250,1000,750` | 1.190067783 |  |
| frozen | 0 | `1,1,1` | 1.000000000 |  |
| frozen | 1 | `1,1,1.25` | 0.881945863 | yes |
| frozen | 2 | `1,1,1.5` | 0.982578972 |  |
| frozen | 3 | `1,1,2` | 4.961052852 |  |

Every run matched its planned constants, manifest, binary hashes and archived runner
source hashes. Analysis and integration input hashes were rechecked against preserved raw
files. No current executable was run and no pilot or held-out input was admitted.

Small calibration sample and finite candidate sets; selections are not evidence of held-out performance benefit or global optimality. Regimes and blocks receive equal weight after normalization within each family. VM interference and fixed observation instrumentation remain. Kernel consumption is not independently recorded in the ordinary calibration runs; separate diagnostic integration receipts establish that gate.

The sibling JSON preserves exact scores, per-cell ratios, individual run metrics,
all checked input hashes and recorded integration limitations.
