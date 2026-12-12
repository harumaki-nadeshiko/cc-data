#!/usr/bin/env python3
"""Docker-only, frozen-binary UBCC direct-O3 gate and M1/M2 regression.

No builds, no HA-VI arm, no retired lifecycle scenarios. Reuses the project's
5/17/7 weighted scheduler and 5s/120s protocol watchdog.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import time

import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as matrix


def items():
    result = []
    for config in matrix.configurations():
        if config['tc'] not in (254, 264) or config['arm'] == 'ha-vi':
            continue
        if config['tc'] == 254 and config['variant'] != 'context':
            continue
        result.append(dict(config, stage='short', rounds=10, seed=101,
                           group='direct-o3', entry='ordinary', single_lifecycle=False))
    for tc in (241, 242, 249, 253, 246):
        for topo in ('2n1s', '8n1s'):
            for arm in ('vanilla', 'optimized'):
                for entry in ('lse', 'llsc'):
                    item = dict(tc=tc, topo=topo, arm=arm, entry=entry, seed=101,
                                rounds=100, threads=1, group='m1m2', stage='regression',
                                cpu_model='timing', cluster='m1m2', single_lifecycle=False)
                    item.update(matrix.legacy.item_contract(item))
                    item['config_id'] = f'tc{tc}-{topo}-{arm}-{entry}'
                    result.append(item)
    for index, item in enumerate(result):
        item.update(index=index, shard=index % 8,
                    item_id='pristine-' + item['config_id'],
                    workload=f'build/m1/workloads/tc{item["tc"]}_{item["topo"]}.elf')
        item.update(matrix.legacy.resources(item))
        item.update(matrix.freeze_deadline(item))
    assert len(result) == 64
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--slots', type=int, default=192)
    parser.add_argument('--ram-gib', type=int, default=400)
    parser.add_argument('--jobs', type=int, default=32)
    args = parser.parse_args()
    if not Path('/.dockerenv').is_file():
        parser.error('Docker ubcc-dev:ubuntu20.04 required')
    output = frozen.repo_path(args.output)
    if output.exists():
        parser.error('output must be new')
    args.ram_gib = min(args.ram_gib, matrix.legacy.available_ram_gib())
    source = frozen.source_snapshot()
    paths = [Path('build/ARM/gem5.opt')] + [Path('build/bin') / name for name in
             ('ubio', 'networksim', 'barrier_manager')]
    paths += sorted({Path(i['workload']) for i in items()})
    artifacts = {str(p): frozen.sha256(frozen.ROOT / p) for p in paths}
    identity = dict(source_sha256=source['sha256'],
                    binary_sha256=frozen.digest_json(artifacts), model_sha256='not-required')
    epoch = dict(status='PASS', identity=identity, artifacts=artifacts)
    guard = frozen.FrozenArtifacts(epoch)
    manifest = matrix.bind_identity(items(), epoch)
    output.mkdir(parents=True)
    frozen.write_json(output / 'manifest.json', manifest)
    frozen.write_json(output / 'build.json', dict(epoch, source=source,
                      docker_image='ubcc-dev:ubuntu20.04', hostname=os.uname().nodename))
    results = {}
    started = time.time()
    def persist():
        rows = sorted(results.values(), key=lambda r: r['index'])
        summary = dict(total=len(manifest), completed=len(rows),
                       counts=dict(Counter(r['status'] for r in rows)),
                       by_tc={str(tc): dict(Counter(r['status'] for r in rows if r['tc'] == tc))
                              for tc in (254, 264, 241, 242, 249, 253, 246)},
                       failing_set=[dict(item_id=r['item_id'], reason=r['reason'], log_base=r['log_base'])
                                    for r in rows if r['status'] != 'PASS'],
                       started=started, elapsed_sec=time.time() - started)
        frozen.write_json(output / 'results.json', rows)
        frozen.write_json(output / 'summary.json', summary)
        return summary
    for row in matrix.schedule(manifest, args, output, guard, telemetry=lambda stats:
                               frozen.write_json(output / 'scheduler.json', stats)):
        results[row['item_id']] = row
        persist()
        print(f'[{len(results)}/{len(manifest)}] {row["status"]} {row["item_id"]} {row["reason"]}', flush=True)
    for path, digest in artifacts.items():
        if frozen.sha256(frozen.ROOT / path) != digest:
            raise RuntimeError('artifact changed: ' + path)
    if frozen.source_snapshot()['sha256'] != source['sha256']:
        raise RuntimeError('source changed during run')
    summary = persist()
    summary['final_hash_check'] = 'PASS'
    frozen.write_json(output / 'summary.json', summary)
    print(json.dumps(summary), flush=True)
    return 0 if summary['counts'].get('PASS') == len(manifest) else 1


if __name__ == '__main__':
    raise SystemExit(main())
