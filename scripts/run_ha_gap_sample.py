#!/usr/bin/env python3
"""Docker-only HA gap sample; stop admission and peers on first non-PASS."""
import argparse
from collections import Counter
from pathlib import Path
import threading
import time
import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as matrix
import run_remaining_retest as baseline


def items():
    selected = []
    indexes = {0, 2, 4, 6, 8, 10, 12, 14, 16, 18, 24, 25, 32, 40, 48, 56}
    for old in baseline.items():
        if old.get('repetition') != 0 and old['group'] != 'negative':
            continue
        if old['group'] != 'negative' and old['original_index'] not in indexes:
            continue
        item = dict(old)
        item.update(arm='ha-vi', item_id='ha-sample-' + old['item_id'])
        if 'config_id' in item:
            item['config_id'] = 'ha-' + item['config_id']
        selected.append(item)
    for old in baseline.items():
        if old.get('repetition') == 0 and old.get('original_index') in (0, 7, 12, 19, 25, 57):
            selected.append(dict(old, item_id='ubcc-reg-' + old['item_id']))
    return selected


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--slots', type=int, default=28)
    p.add_argument('--jobs', type=int, default=4)
    p.add_argument('--ram-gib', type=int, default=80)
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('Docker required')
    output = frozen.repo_path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    selected = items()
    # Exercise former failures first, while retaining real parallel admission.
    for item in selected:
        if item['tc'] == 254 and item.get('monitor') == 'legacy':
            item['predicted_sec'] = 1000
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
    args.stop_on_fail = True
    args.stop_event = threading.Event()
    args.archive_logs = False
    results = []
    started = time.time()
    for row in matrix.schedule(manifest, args, output, frozen.FrozenArtifacts(epoch),
            telemetry=lambda stats: frozen.write_json(output / 'scheduler.json', stats)):
        results.append(row)
        if row['status'] != 'PASS':
            args.stop_event.set()
        frozen.write_json(output / 'results.json', results)
        frozen.write_json(output / 'summary.json', dict(total=len(manifest), completed=len(results),
            counts=dict(Counter(r['status'] for r in results)), elapsed_sec=time.time()-started,
            full_pass=len(results)==len(manifest) and all(r['status']=='PASS' for r in results)))
        print(row['status'], row['item_id'], row['reason'], flush=True)
    return int(len(results)!=len(manifest) or any(r['status']!='PASS' for r in results))


if __name__ == '__main__':
    raise SystemExit(main())
