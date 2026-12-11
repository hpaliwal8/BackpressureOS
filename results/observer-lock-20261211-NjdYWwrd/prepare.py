"""Freeze the 30-trace observer-lock experiment before any performance trials."""
from datetime import datetime, timezone
import json
from pathlib import Path
import random
import shutil
import sys
import tarfile

OUT = Path(__file__).resolve().parent
ROOT = OUT.parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
from run_campaign import digest
from workload_manifest import frozen_cohorts

PREVIOUS = ROOT / 'results/vm-reevaluation-20261210-RpyVrITt/evaluation'
DEST = OUT / 'campaign'
ORDER_SEED = 2026121101
ARMS = [('cost', 'inside'), ('full', 'inside'), ('cost', 'outside'), ('full', 'outside')]


def main():
    previous = json.loads((PREVIOUS / 'plan.json').read_text())
    if digest(PREVIOUS / 'plan.json') != (PREVIOUS / 'plan.sha256').read_text().split()[0]:
        raise ValueError('December plan digest changed')
    config = dict(previous['configuration'], rates={'contended': 105}, order_seed=ORDER_SEED,
                  instrumentation='20 ms observer, lock timing in both arms, kernel events off')
    binaries = {name: digest(ROOT / name) for name in previous['binary_sha256']}
    changes = {name for name in binaries if binaries[name] != previous['binary_sha256'][name]}
    if changes != {'target/release/bpos-benchmark'}:
        raise ValueError(f'unexpected changed binaries: {changes}')
    paths = list(previous['runner_source_sha256']) + [
        'scripts/analyze_campaign.py', 'crates/bpos-benchmark/src/main.rs',
        'crates/bpos-controller/src/main.rs', 'crates/bpos-policy/src/lib.rs',
        'crates/bpos-ipc/src/lib.rs', 'bpf/scx_bpos.bpf.c']
    selected = {s['block']: s for s in previous['runs']
                if s['regime'] == 'contended' and s['mode'] == 'cost'}
    if set(selected) != set(range(1, 31)):
        raise ValueError('expected all original middle-load manifests')
    DEST.mkdir()
    (DEST / 'manifests').mkdir()
    blocks = sorted(selected)
    rng = random.Random(ORDER_SEED)
    rng.shuffle(blocks)
    runs = []
    for group in range(0, len(blocks), 4):
        arms = list(ARMS)
        rng.shuffle(arms)
        orders = list(range(4))
        rng.shuffle(orders)
        for block, shift in zip(blocks[group:group + 4], orders):
            spec = selected[block]
            path = DEST / spec['manifest']
            shutil.copyfile(PREVIOUS / spec['manifest'], path)
            shutil.copyfile((PREVIOUS / spec['manifest']).with_suffix('.json'), path.with_suffix('.json'))
            if digest(path) != spec['manifest_sha256']:
                raise ValueError(f'manifest mismatch: {path}')
            frozen_cohorts(path, config, 'contended')
            for slot in (0, 1, 3, 2):
                mode, placement = arms[(slot + shift) % 4]
                label = f'{placement}-{mode}'
                runs.append(dict(spec, id=f'b{block:02}-{label}', mode=mode, label=label,
                                 observer_read_under_lock=placement == 'inside'))
    plan = {
        'schema': 'bpos-observer-lock-v1', 'role': 'observer-lock',
        'created_utc': datetime.now(timezone.utc).isoformat(), 'frozen_before_execution': True,
        'configuration': config, 'binary_sha256': binaries,
        'runner_source_sha256': {name: digest(ROOT / name) for name in paths},
        'previous_plan_sha256': digest(PREVIOUS / 'plan.json'),
        'protocol_sha256': digest(OUT / 'protocol.md'),
        'primary': 'Paired difference in the full-minus-cost mean transition area gap: outside minus inside.',
        'runs': runs,
    }
    with tarfile.open(OUT / 'frozen-build.tar.gz', 'x:gz') as archive:
        for name in [*paths, *binaries]:
            archive.add(ROOT / name, arcname=name)
    file = DEST / 'plan.json'
    file.write_text(json.dumps(plan, indent=2) + '\n')
    (DEST / 'plan.sha256').write_text(digest(file) + '  plan.json\n')
    print(f'{len(runs)} timed runs, {len(blocks)} blocks. {digest(file)}')


if __name__ == '__main__':
    main()
