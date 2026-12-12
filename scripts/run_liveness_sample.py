#!/usr/bin/env python3
"""Two-phase 36-item sample, Docker only; original 609 plan stays untouched."""
import argparse
from collections import Counter
from pathlib import Path
import time
import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as matrix
import run_upgrade_orphan_retest as original


def items():
    all_items, _ = original.items()
    selected = []
    def add(**spec):
        match = [i for i in all_items if all(i.get(k) == v for k, v in spec.items())]
        assert len(match) == 1, (spec, len(match))
        if match[0] not in selected: selected.append(match[0])
    for variant, arm in (('dmb-ish', 'vanilla'), ('dmb-ish', 'optimized'), ('dsb-ish', 'vanilla')):
        add(tc=260, variant=variant, topo='2n2s', arm=arm, group='short')
    for arm in ('vanilla', 'optimized'):
        add(tc=261, topo='8n1s', arm=arm, group='short')
    for tc, variant in ((262, 'queue-capacity'), (263, 'acquire-rmw-relay')):
        for topo in matrix.TOPOS:
            add(tc=tc, variant=variant, topo=topo, arm='optimized', group='short')
    for tc in (241, 242, 246, 249, 253):
        for arm in ('vanilla', 'optimized'):
            spec = dict(tc=tc, topo='2n1s', arm=arm, group='regression48')
            if tc in (241, 242, 249): spec['llsc_mode'] = 'token'
            if tc in (241, 242, 246): spec['entry'] = 'llsc'
            if tc == 253: spec['llsc_mode'] = 'legacy'
            add(**spec)
    for tc in (256, 257, 259):
        for topo, variant in (('2n1s', 'relaxed'), ('8n1s', 'dmb-osh'), ('2n2s', 'dsb-ish')):
            add(tc=tc, topo=topo, variant=variant, domain='split-ISH', arm='optimized', group='short')
    # Exact previous verifier/watchdog survivor targets, plus the checker-timeout target.
    for topo, arm in (('2n1s', 'optimized'), ('8n1s', 'optimized'), ('2n1s', 'vanilla')):
        add(tc=260, variant='dmb-ish', topo=topo, arm=arm, group='short')
    for tc in (250, 251, 252): add(tc=tc, group='negative')
    assert len(selected) == 36, len(selected)
    return selected


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--slots', type=int, default=384)
    p.add_argument('--jobs', type=int, default=32)
    p.add_argument('--ram-gib', type=int, default=680)
    p.add_argument('--disk-reserve-gib', type=int, default=32)
    p.add_argument('--observation-timeout-sec', type=int, default=600)
    args = p.parse_args()
    if not Path('/.dockerenv').exists(): p.error('Docker ubcc-dev:ubuntu20.04 required')
    if not 17 <= args.slots <= 384: p.error('17..384 weighted slots required')
    output = frozen.repo_path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    selected = items()
    for item in selected:
        item.update(observation_timeout_sec=args.observation_timeout_sec, observation_max_sec=1200)
    args.disk_guard = matrix.DiskAdmission(output, args.disk_reserve_gib * 2**30)
    args.archive_logs = True
    names = ['build/ARM/gem5.opt'] + ['build/bin/' + n for n in ('ubio', 'networksim', 'barrier_manager')]
    names += sorted({i['workload'] for i in selected})
    artifacts = {n: frozen.sha256(frozen.ROOT / n) for n in names}
    source = frozen.source_snapshot()
    epoch = dict(status='PASS', source=source, artifacts=artifacts, identity=dict(
        source_sha256=source['sha256'], binary_sha256=frozen.digest_json(artifacts),
        model_sha256=frozen.model_snapshot()['sha256']))
    manifest = matrix.bind_identity(selected, epoch)
    frozen.write_json(output / 'build.json', epoch)
    frozen.write_json(output / 'manifest.json', manifest)
    args.ram_gib = min(args.ram_gib, matrix.legacy.available_ram_gib())
    started, results = time.time(), []
    def persist():
        frozen.write_json(output / 'results.json', results)
        frozen.write_json(output / 'summary.json', dict(total=len(manifest), completed=len(results),
            counts=dict(Counter(r['status'] for r in results)), elapsed_sec=time.time() - started,
            gem5_sha256=artifacts['build/ARM/gem5.opt']))
    persist()
    for row in matrix.schedule(manifest, args, output, frozen.FrozenArtifacts(epoch),
            telemetry=lambda stats: frozen.write_json(output / 'scheduler.json', stats)):
        results.append(row)
        persist()
        print('[%d/%d] %s %s %s' % (len(results), len(manifest), row['status'], row['item_id'], row['reason']), flush=True)
    for name in artifacts:
        if frozen.sha256(frozen.ROOT / name) != artifacts[name]: raise RuntimeError('artifact changed: ' + name)
    if frozen.source_snapshot()['sha256'] != source['sha256']: raise RuntimeError('source changed during sample')
    frozen.write_json(output / 'final-hash-check.json', dict(status='PASS', finished=time.time()))
    return int(any(r['status'] != 'PASS' for r in results))


if __name__ == '__main__': raise SystemExit(main())
