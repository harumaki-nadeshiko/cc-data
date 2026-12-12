#!/usr/bin/env python3
"""Frozen Docker HA acceptance: 24x10 -> 24x1000 -> exact 205-item full."""
import argparse
import json
import math
import os
from pathlib import Path

import phase1_artifacts as frozen
import run_ha_full as ha


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--weights-from', type=Path, required=True)
    parser.add_argument('--cores', type=int, default=30)
    parser.add_argument('--ram-gib', type=int, default=90)
    parser.add_argument('--disk-reserve-gib', type=int, default=32)
    args = parser.parse_args()
    if not Path('/.dockerenv').exists():
        parser.error('Docker ubcc-dev:ubuntu20.04 required')
    if not 17 <= args.cores <= len(os.sched_getaffinity(0)):
        parser.error('invalid core budget')
    args.slots = args.jobs = args.checker_jobs = args.cores
    args.ram_gib = min(args.ram_gib, ha.base.legacy.available_ram_gib())
    output = frozen.repo_path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    weights = json.loads(frozen.repo_path(args.weights_from).read_text())
    if any(weights['samples'].get(t, 0) < 3 for t in ha.base.TOPOS):
        parser.error('missing measured topology core weights')
    selected, blocked = ha.items(True)
    assert len(selected) == 205 and not blocked
    lifecycle = [i for i in selected if i['tc'] == 254]
    assert len(lifecycle) == 24
    names = ['build/ARM/gem5.opt', 'build/streaming_order_checker']
    names += ['build/bin/' + n for n in ('ubio', 'networksim', 'barrier_manager')]
    names += sorted({i['workload'] for i in selected})
    artifacts = {name: frozen.sha256(frozen.ROOT / name) for name in names}
    source = frozen.source_snapshot()
    epoch = dict(status='PASS', source=source, artifacts=artifacts, identity=dict(
        source_sha256=source['sha256'], binary_sha256=frozen.digest_json(artifacts),
        model_sha256=frozen.model_snapshot()['sha256']))
    frozen.write_json(output / 'build.json', epoch)
    stages = []
    for name, plan, rounds in (('lifecycle-10', lifecycle, 10),
                               ('lifecycle-1000', lifecycle, 1000),
                               ('full', selected, None)):
        if frozen.source_snapshot()['sha256'] != source['sha256']:
            raise RuntimeError('source changed between acceptance stages')
        if any(frozen.sha256(frozen.ROOT / p) != digest for p, digest in artifacts.items()):
            raise RuntimeError('artifact changed between acceptance stages')
        items = [dict(i) for i in plan]
        for item in items:
            if rounds is not None:
                item['rounds'] = rounds
            item['slots'] = max(1, math.ceil(weights['peak_cores'][item['topo']] * 1.15))
        ok, monitor = ha.run(output / name, items, [], args, epoch, name != 'full')
        # PASS is not transferable to a modified source or executable.
        unchanged = frozen.source_snapshot()['sha256'] == source['sha256'] and all(
            frozen.sha256(frozen.ROOT / p) == digest for p, digest in artifacts.items())
        ok = ok and unchanged
        stages.append(dict(stage=name, passed=ok, source_unchanged=unchanged,
                           summary=str(output / name / 'summary.json')))
        frozen.write_json(output / 'acceptance.json', dict(stages=stages,
            complete=name == 'full', passed=name == 'full' and ok,
            lifecycle_drain_scope='local-cpu-ruby', cores=args.cores,
            scratch='real disk', prior_passes_reused=0))
        if not ok:
            return 1
        # Never reduce historical measured peaks based on contention-throttled
        # samples. Resource budgets only control admission, never terminate DUTs.
        for topo in ha.base.TOPOS:
            weights['peak_cores'][topo] = max(weights['peak_cores'][topo], monitor.weights[topo])
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
