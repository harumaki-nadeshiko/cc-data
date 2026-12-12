#!/usr/bin/env python3
"""Docker-only integrated 192 + 3 retest; never edits historical records."""
import argparse
from collections import Counter
from pathlib import Path
import time
import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as matrix
import run_pristine_o3_ubcc as pristine


def items():
    result = []
    for repetition, seed in enumerate((101, 202, 303)):
        for index, original in enumerate(pristine.items()):
            item = dict(original, seed=seed, repetition=repetition, original_index=index,
                        item_id='remaining-r%d-i%02d-s%d' % (repetition, index, seed),
                        index=len(result))
            result.append(item)
    for tc in (250, 251, 252):
        item = dict(tc=tc, topo='2n1s', arm='optimized', entry='llsc', seed=101,
                    rounds=3, threads=1, group='negative', stage='regression',
                    cpu_model='timing', cluster='negative', single_lifecycle=False,
                    llsc_mode='token', contract='token-cancel-safety',
                    item_id='negative-tc%d-token' % tc, index=len(result), shard=0,
                    workload='build/m1/workloads/tc%d_2n1s.elf' % tc)
        item.update(matrix.legacy.resources(item))
        item.update(matrix.freeze_deadline(item))
        result.append(item)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--slots', type=int, default=384)
    parser.add_argument('--jobs', type=int, default=76)
    parser.add_argument('--ram-gib', type=int, default=900)
    parser.add_argument('--smoke', action='store_true')
    parser.add_argument('--only', help='comma-separated original item indexes, seed101 only')
    args = parser.parse_args()
    if not Path('/.dockerenv').exists():
        parser.error('Docker ubcc-dev:ubuntu20.04 required')
    output = frozen.repo_path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    selected = items()
    if args.smoke:
        selected = [i for i in selected if i['item_id'] in
                    ('remaining-r0-i07-s101', 'remaining-r0-i12-s101',
                      'negative-tc250-token', 'negative-tc251-token', 'negative-tc252-token')]
    if args.only:
        selected = [i for i in selected if i.get('repetition') == 0 and
                    i.get('original_index') in set(map(int, args.only.split(',')))]
    source = frozen.source_snapshot()
    paths = ['build/ARM/gem5.opt'] + ['build/bin/' + n for n in ('ubio', 'networksim', 'barrier_manager')]
    paths += sorted({i['workload'] for i in selected})
    artifacts = {p: frozen.sha256(frozen.ROOT / p) for p in paths}
    epoch = dict(status='PASS', source=source, artifacts=artifacts, identity=dict(
        source_sha256=source['sha256'], binary_sha256=frozen.digest_json(artifacts), model_sha256='not-required'))
    manifest = matrix.bind_identity(selected, epoch)
    guard = frozen.FrozenArtifacts(epoch)
    frozen.write_json(output / 'build.json', epoch)
    frozen.write_json(output / 'manifest.json', manifest)
    args.ram_gib = min(args.ram_gib, matrix.legacy.available_ram_gib())
    started = time.time()
    results = []
    for row in matrix.schedule(manifest, args, output, guard,
                               telemetry=lambda stats: frozen.write_json(output / 'scheduler.json', stats)):
        results.append(row)
        frozen.write_json(output / 'results.json', results)
        summary = dict(total=len(manifest), completed=len(results),
            counts=dict(Counter(r['status'] for r in results)),
            matrix=dict(Counter(r['status'] for r in results if r['group'] != 'negative')),
            negatives=dict(Counter(r['status'] for r in results if r['group'] == 'negative')),
            by_tc={str(tc): dict(Counter(r['status'] for r in results if r['tc'] == tc))
                   for tc in (241, 242, 246, 249, 250, 251, 252, 253, 254, 264)},
            failing_set=[dict(item_id=r['item_id'], tc=r['tc'], reason=r['reason'], log_base=r['log_base'])
                         for r in results if r['status'] != 'PASS'],
            elapsed_sec=time.time() - started)
        frozen.write_json(output / 'summary.json', summary)
        print('[%d/%d] %s %s %s' % (len(results), len(manifest), row['status'], row['item_id'], row['reason']), flush=True)
    for item in manifest:
        guard.check(item['workload'])
    if frozen.source_snapshot()['sha256'] != source['sha256']:
        raise RuntimeError('source changed during retest')
    summary['final_hash_check'] = 'PASS'
    frozen.write_json(output / 'summary.json', summary)
    return 0 if all(r['status'] == 'PASS' for r in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
