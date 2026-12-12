#!/usr/bin/env python3
"""Docker-only TC254/264 90x10 gate, followed by 90x1000 only if all pass.

Uses the existing weighted matrix scheduler and frozen build; never compiles
and never launches the unrelated 558 sweep.
"""
import argparse
from collections import Counter
import json
import os
from pathlib import Path
import sys
import time

import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as matrix


def items(rounds):
    result = []
    for config in matrix.configurations():
        if config['tc'] not in (254, 264):
            continue
        item = dict(config, stage='short', seed=101, rounds=rounds,
                    group='single-model', entry='ordinary', single_lifecycle=True)
        item['item_id'] = f'o3-r{rounds}-{item["config_id"]}-s101'
        item['shard'] = int(frozen.digest_json([item['config_id'], 101]), 16) % 8
        item['index'] = len(result)
        item['workload'] = f'build/m1/workloads/tc{item["tc"]}_{item["topo"]}.elf'
        item.update(matrix.legacy.resources(item))
        item.update(matrix.freeze_deadline(item))
        result.append(item)
    assert len(result) == 90
    return result


def persist(output, manifest, results, plan):
    summary = matrix.persist(output, manifest, results, plan)
    summary['status'] = ('PASS' if summary['counts']['PASS'] == len(manifest) and
                         plan['final_hash_check'] == 'PASS' else
                         'PENDING' if summary['counts']['PENDING'] else 'FAIL')
    summary['phase1_complete'] = False
    summary['by_tc'] = {str(tc): dict(Counter(results.get(i['item_id'], {}).get('status', 'PENDING')
                                            for i in manifest if i['tc'] == tc)) for tc in (254, 264)}
    frozen.write_json(output / 'summary.json', summary)
    return summary


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--slots', type=int, default=384)
    p.add_argument('--ram-gib', type=int, default=700)
    p.add_argument('--jobs', type=int, default=76)
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('Docker ubcc-dev:ubuntu20.04 required')
    output = frozen.repo_path(args.output)
    if output.exists() and any(output.iterdir()):
        p.error('output must be new/empty')
    cpus = len(os.sched_getaffinity(0))
    args.ram_gib = min(args.ram_gib, matrix.legacy.available_ram_gib())
    if not 17 <= args.slots <= cpus - 16 or args.ram_gib < 24 or args.jobs < 1:
        p.error('invalid CPU/RAM budget')
    epoch = frozen.load_epoch(frozen.ROOT / 'build/m1/epoch.json')
    guard = frozen.FrozenArtifacts(epoch)
    output.mkdir(parents=True, exist_ok=True)
    frozen.write_json(output / 'build.json', epoch)
    summaries = {}
    passed = True
    for rounds in (10, 1000):
        directory = output / f'rounds-{rounds}'
        directory.mkdir()
        manifest = matrix.bind_identity(items(rounds), epoch)
        frozen.write_json(directory / 'manifest.json', manifest)
        plan = dict(scope='TC254/TC264 only', slots=args.slots, ram_gib=args.ram_gib,
                    jobs=args.jobs, rounds=rounds, configurations=len(manifest), gates_pass=True,
                    epoch_sha256=epoch['epoch_sha256'], started=time.time(), final_hash_check='PENDING')
        results = {}
        if not passed:
            results = {i['item_id']: matrix.blocked(i, ['36x10'], '36x10 gate failed') for i in manifest}
        else:
            for row in matrix.schedule(manifest, args, directory, guard, telemetry=lambda stats:
                                      frozen.write_json(directory / 'scheduler.json', stats)):
                results[row['item_id']] = row
                persist(directory, manifest, results, plan)
                print(f'[{rounds} rounds {len(results)}/36] {row["status"]} {row["config_id"]}', flush=True)
        frozen.verify_epoch(epoch)
        plan.update(final_hash_check='PASS', finished=time.time())
        plan['elapsed_sec'] = plan['finished'] - plan['started']
        frozen.write_json(directory / 'plan.json', plan)
        summary = persist(directory, manifest, results, plan)
        summaries[str(rounds)] = summary
        passed = passed and summary['status'] == 'PASS'
        frozen.write_json(output / 'summary.json', summaries)
        print(json.dumps(dict(rounds=rounds, counts=summary['counts'], by_tc=summary['by_tc'])), flush=True)
    return 0 if passed else 1


if __name__ == '__main__':
    sys.exit(main())
