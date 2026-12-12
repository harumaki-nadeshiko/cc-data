#!/usr/bin/env python3
"""TC260 TEST-ONLY repair: frozen Docker-only 36-item sample and disabled gate."""
import argparse
from collections import Counter
from pathlib import Path
import time
import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as matrix
import run_liveness_sample as sample
import bounded_logs


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--slots', type=int, default=384)
    p.add_argument('--jobs', type=int, default=32)
    p.add_argument('--ram-gib', type=int, default=680)
    p.add_argument('--smoke', action='store_true')
    p.add_argument('--smoke-topo', choices=matrix.TOPOS, default='2n1s')
    p.add_argument('--smoke-rounds', type=int, default=1)
    p.add_argument('--disabled-only', action='store_true')
    args = p.parse_args()
    if not Path('/.dockerenv').exists(): p.error('Docker ubcc-dev:ubuntu20.04 required')
    if not 17 <= args.slots <= 384: p.error('17..384 weighted slots required')
    output = frozen.repo_path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    selected = sample.items()
    if args.smoke or args.disabled_only:
        selected = [dict(next(i for i in selected if i['tc'] == 260 and
            i['topo'] == args.smoke_topo and i['arm'] == 'optimized'),
            rounds=args.smoke_rounds if args.smoke else 1)]
        for i in selected:
            i['item_id'] = ('disabled-gate-' if args.disabled_only else 'smoke-') + i['item_id']
            i.update(matrix.freeze_deadline(i))
    args.disk_guard = matrix.DiskAdmission(output, 32 * 2**30)
    args.archive_logs = True
    if args.disabled_only:
        original = matrix.environment
        def disabled(item, *rest):
            env = original(item, *rest)
            env['EP_SE_PRIMITIVES'] = '0'
            return env
        matrix.environment = disabled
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
    for row in matrix.schedule(manifest, args, output, frozen.FrozenArtifacts(epoch),
            telemetry=lambda stats: frozen.write_json(output / 'scheduler.json', stats)):
        if args.disabled_only:
            marker = any('TEST_ONLY_PRIMITIVE_REJECTED' in line
                for path in Path(row['guest_output']).rglob('simout*') if path.is_file()
                for line in bounded_logs.lines(path))
            # A verifier PASS, silent skip, or a timeout can NEVER satisfy this negative.
            row['observed_status'] = row['status']
            row['status'] = 'PASS' if marker and not row['verified'] and row['status'] == 'FAIL' else 'FAIL'
            row['reason'] = 'EP_SE_PRIMITIVES=0; explicit rejection; workload nonzero; verifier not passed' if row['status'] == 'PASS' else 'disabled gate negative missing explicit rejection'
        results.append(row)
        frozen.write_json(output / 'results.json', results)
        frozen.write_json(output / 'summary.json', dict(total=len(manifest), completed=len(results),
            counts=dict(Counter(r['status'] for r in results)), elapsed_sec=time.time() - started))
        print('[%d/%d] %s %s %s' % (len(results), len(manifest), row['status'], row['item_id'], row['reason']), flush=True)
    for name in artifacts:
        if frozen.sha256(frozen.ROOT / name) != artifacts[name]: raise RuntimeError('artifact changed: ' + name)
    if frozen.source_snapshot()['sha256'] != source['sha256']: raise RuntimeError('source changed during sample')
    frozen.write_json(output / 'final-hash-check.json', dict(status='PASS', finished=time.time()))
    return int(any(r['status'] != 'PASS' for r in results))


if __name__ == '__main__': raise SystemExit(main())
