#!/usr/bin/env python3
"""New immutable 558 short-plan / exact 48 regression / 3 token receipts."""
import argparse
from collections import Counter
import gzip
import hashlib
from pathlib import Path
import time
import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as matrix


def items():
    runnable, blocked = [], []
    for config in matrix.configurations():
        if config['tc'] == 254:
            continue
        item = dict(config, stage='short', rounds=1000, seed=101,
                    group='short', entry='ordinary', single_lifecycle=True)
        item['item_id'] = 'short-' + item['config_id'] + '-s101'
        if item['arm'] == 'ha-vi':
            blocked.append(matrix.blocked(item, [], 'UBCC short-gate only; HA arm out of scope'))
        else:
            runnable.append(item)
    # Original 558 plan, not substituted with the implemented plain LL/SC pair.
    for variant in ('context', 'migration', 'drain', 'pending-ll'):
        for monitor in ('legacy', 'token'):
            for topo in matrix.TOPOS:
                for arm in matrix.ARMS:
                    item = dict(tc=254, variant=variant, monitor=monitor, topo=topo,
                                arm=arm, group='short', stage='short', rounds=1000,
                                seed=101, item_id=f'short-tc254-{variant}-{monitor}-{topo}-{arm}-s101')
                    blocked.append(matrix.blocked(item, [],
                        'TC254 lifecycle workload/launch contract not implemented' if arm != 'ha-vi'
                        else 'UBCC short-gate only; HA arm out of scope'))
    for old in matrix.r2_fix_retest.gate(1000):
        runnable.append(dict(old, group='regression48', stage='regression',
                             cpu_model='timing', cluster='regression48',
                             config_id=old['item_id'], item_id='regression-' + old['item_id']))
    for tc in (250, 251, 252):
        runnable.append(dict(tc=tc, topo='2n1s', arm='optimized', entry='llsc',
            seed=101, rounds=3, threads=1, group='negative', stage='regression',
            cpu_model='timing', cluster='negative', llsc_mode='token',
            contract='token-cancel-safety', item_id=f'negative-tc{tc}-token'))
    for index, item in enumerate(runnable):
        item.update(index=index, shard=index % 8,
                    workload=f'build/m1/workloads/tc{item["tc"]}_{item["topo"]}.elf')
        item.update(matrix.legacy.resources(item))
        item.update(matrix.freeze_deadline(item))
    assert len(runnable) == 324 + 48 + 3 and len(blocked) == 234
    return runnable, blocked


def archive_success(row):
    """Only closed, verified logs; lossless receipt precedes raw-file removal."""
    if row['status'] != 'PASS':
        return
    for root in (Path(row['log_base']), Path(row['guest_output'])):
        for path in sorted(root.rglob('*')):
            if not path.is_file() or path.stat().st_size < 2**20 or path.suffix not in ('.log', '.txt'):
                continue
            target = path.with_name(path.name + '.gz')
            digest = hashlib.sha256()
            with path.open('rb') as src, gzip.open(target, 'wb', compresslevel=1) as dst:
                for block in iter(lambda: src.read(65536), b''):
                    digest.update(block); dst.write(block)
            check = hashlib.sha256()
            with gzip.open(target, 'rb') as src:
                for block in iter(lambda: src.read(65536), b''):
                    check.update(block)
            if check.digest() != digest.digest():
                raise RuntimeError('archive hash mismatch: ' + str(path))
            frozen.write_json(path.with_name(path.name + '.archive.json'), dict(
                raw_log_path=str(path), archive_path=str(target), sha256=digest.hexdigest(),
                raw_bytes=path.stat().st_size, lossless_verified=True))
            path.unlink()


def preflight_items(selected):
    """Six exact full-plan items, with the same 1,000-round contracts."""
    specs = (
        dict(tc=256, variant='relaxed', topo='2n1s', arm='optimized', group='short'),
        dict(tc=256, variant='dmb-osh', topo='8n1s', arm='vanilla', group='short'),
        dict(tc=262, variant='queue-capacity', topo='2n1s', arm='optimized', group='short'),
        dict(tc=263, variant='acquire-rmw-relay', topo='2n1s', arm='optimized', group='short'),
        dict(tc=249, topo='2n1s', arm='optimized', llsc_mode='token', group='regression48'),
        dict(tc=241, topo='2n1s', arm='optimized', entry='llsc', group='regression48'))
    result = []
    for spec in specs:
        matches = [i for i in selected if all(i.get(k) == v for k, v in spec.items())]
        assert len(matches) == 1, (spec, len(matches))
        result.extend(matches)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--slots', type=int, default=384)
    p.add_argument('--jobs', type=int, default=76)
    p.add_argument('--ram-gib', type=int, default=680)
    p.add_argument('--disk-reserve-gib', type=int, default=40)
    p.add_argument('--run-log-limit-gib', type=int, default=16)
    p.add_argument('--preflight', action='store_true', help='six exact items; no full-run admission')
    args = p.parse_args()
    if not Path('/.dockerenv').exists(): p.error('Docker ubcc-dev:ubuntu20.04 required')
    if not 17 <= args.slots <= 384: p.error('weighted slots must be 17..384')
    started = time.time()
    output = frozen.repo_path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    args.ram_gib = min(args.ram_gib, matrix.legacy.available_ram_gib())
    args.disk_guard = matrix.DiskAdmission(output, args.disk_reserve_gib * 2**30,
                                         args.run_log_limit_gib * 2**30)
    selected, results = items()
    if args.preflight:
        selected, results = preflight_items(selected), []
    total = len(selected) + len(results)
    names = ['build/ARM/gem5.opt'] + ['build/bin/' + n for n in ('ubio', 'networksim', 'barrier_manager')]
    names += sorted({i['workload'] for i in selected})
    artifacts = {n: frozen.sha256(frozen.ROOT / n) for n in names}
    source = frozen.source_snapshot()
    epoch = dict(status='PASS', source=source, artifacts=artifacts, identity=dict(
        source_sha256=source['sha256'], binary_sha256=frozen.digest_json(artifacts),
        model_sha256=frozen.model_snapshot()['sha256']))
    manifest = matrix.bind_identity(selected, epoch)
    frozen.write_json(output / 'build.json', epoch)
    frozen.write_json(output / 'manifest.json', manifest + results)
    frozen.write_json(output / 'plan.json', dict(started=started, slots=args.slots,
        jobs=args.jobs, ram_gib=args.ram_gib, watchdog_sample_sec=5, watchdog_stall_sec=120,
        gem5_sha256=artifacts['build/ARM/gem5.opt'], short_plan=558, regression48=48, negatives=3,
        preflight=args.preflight, total=total))
    def persist():
        def counts(group):
            c = Counter('FAIL' if r['status'] == 'ERROR' else r['status']
                        for r in results if r['group'] == group)
            return {s: c[s] for s in ('PASS', 'FAIL', 'TIMEOUT', 'BLOCKED')}
        summary = dict(completed=len(results), total=total, short=counts('short'),
            regression48=counts('regression48'), negatives=counts('negative'),
            elapsed_sec=time.time() - started,
            failing_set=[{k: r.get(k) for k in ('item_id', 'tc', 'topo', 'arm', 'variant',
                'status', 'reason', 'watchdog_status', 'fatal_message', 'log_base')}
                for r in results if r['status'] != 'PASS'])
        frozen.write_json(output / 'results.json', results)
        frozen.write_json(output / 'summary.json', summary)
        return summary
    persist()
    for row in matrix.schedule(manifest, args, output, frozen.FrozenArtifacts(epoch),
            telemetry=lambda stats: frozen.write_json(output / 'scheduler.json', stats)):
        results.append(row)
        persist()
        print('[%d/%d] %s %s %s' % (len(results), total, row['status'], row['item_id'], row['reason']), flush=True)
        archive_success(row)
    for name in artifacts:
        if frozen.sha256(frozen.ROOT / name) != artifacts[name]:
            raise RuntimeError('artifact changed: ' + name)
    if frozen.source_snapshot()['sha256'] != source['sha256']:
        raise RuntimeError('source changed during retest')
    summary = persist()
    summary.update(final_hash_check='PASS', finished=time.time())
    frozen.write_json(output / 'summary.json', summary)
    return int(any(r['status'] not in ('PASS', 'BLOCKED') for r in results))


if __name__ == '__main__':
    raise SystemExit(main())
