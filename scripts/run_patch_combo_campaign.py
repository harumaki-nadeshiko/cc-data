#!/usr/bin/env python3
"""One Docker-only FIFO-aged weighted pool for the 7x64x3 patch campaign.

Each worker imports the frozen runner/checker from its own combination root;
there is no process-global ROOT mutation, shared IPC, or shared slot sub-pool.
"""
import argparse
from collections import Counter, defaultdict
import concurrent.futures
import csv
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ORDER = ('C1', 'C12', 'C34', 'C1234', 'C0', 'C3', 'C123')
PATCHES = {'C0': (), 'C1': ('p1',), 'C12': ('p1', 'p2'), 'C3': ('p3',),
           'C34': ('p3', 'p4'), 'C123': ('p1', 'p2', 'p3'),
           'C1234': ('p1', 'p2', 'p3', 'p4')}
BUILD = {'C0': 'B0', 'C1': 'C1', 'C12': 'C12', 'C3': 'C3', 'C34': 'C3',
         'C123': 'C123', 'C1234': 'C123'}

def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    temp.replace(path)

def load_module(path, name):
    sys.path.insert(0, str(path.parent))
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

def worker(args):
    root = args.root
    matrix = load_module(root / 'scripts/run_phase1_wrapup_matrix.py', 'combo_matrix')
    item = json.loads(args.item.read_text())
    epoch = json.loads((args.output / 'builds' / (item['combo'] + '.json')).read_text())
    guard = matrix.frozen.FrozenArtifacts(epoch)
    row = matrix.execute(item, args, args.output, guard)
    # Never let another invocation's result file stand in for this worker.
    write(args.receipt, row)
    return 0

def canonical(row):
    return tuple(row.get(k) for k in ('tc', 'topo', 'arm', 'actual_contract',
                 'cpu_model', 'rounds', 'seed', 'repetition', 'variant', 'monitor'))

def persist(output, manifest, results, started):
    rows = sorted(results.values(), key=lambda r: r['index'])
    by_combo = {c: dict(total=192, completed=sum(r['combo'] == c for r in rows),
                       counts=dict(Counter(r['status'] for r in rows if r['combo'] == c)),
                       by_repetition={str(rep): dict(Counter(r['status'] for r in rows
                           if r['combo'] == c and r['repetition'] == rep)) for rep in range(3)},
                       by_tc={str(tc): dict(Counter(r['status'] for r in rows
                           if r['combo'] == c and r['tc'] == tc))
                              for tc in (241, 242, 246, 249, 253, 254, 264)}) for c in ORDER}
    summary = dict(total=len(manifest), completed=len(rows),
                   counts=dict(Counter(r['status'] for r in rows)), by_combo=by_combo,
                   started=started, elapsed_sec=time.time()-started)
    write(output / 'results.json', rows)
    write(output / 'summary.json', summary)
    return summary

def schedule(args, manifest, started):
    pending = list(manifest)
    results, active = {}, {}
    used_slots = used_ram = 0
    last = time.monotonic()
    stats = dict(peak_slots=0, peak_ram_gib=0, peak_jobs=0, slot_seconds=0,
                 ram_gib_seconds=0, started=0, slots=args.slots, ram_gib=args.ram_gib,
                 jobs=args.jobs, launch_order=[], sample_sec=5, stall_sec=120)
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        def execute(item):
            receipt = args.output / 'worker-results' / (item['item_id'] + '.json')
            command = [sys.executable, str(Path(__file__).resolve()), '--worker',
                       '--root', str(args.roots / item['combo']), '--output', str(args.output),
                       '--item', str(args.output / 'items' / (item['item_id'] + '.json')),
                       '--receipt', str(receipt)]
            with (args.output / 'workers' / (item['item_id'] + '.log')).open('w') as stream:
                code = subprocess.call(command, stdout=stream, stderr=subprocess.STDOUT)
            if not receipt.exists():
                return dict(item, status='ERROR', verified=False, exit_code=code,
                            reason='worker has no receipt', elapsed_sec=0)
            return json.loads(receipt.read_text())
        while pending or active:
            now = time.monotonic()
            stats['slot_seconds'] += used_slots * (now-last)
            stats['ram_gib_seconds'] += used_ram * (now-last)
            last = now
            # Scan in original round-robin order. Skips keep their FIFO age.
            for item in list(pending):
                if len(active) >= args.jobs: break
                if used_slots + item['slots'] > args.slots or used_ram + item['ram_gib'] > args.ram_gib:
                    continue
                active[pool.submit(execute, item)] = item
                pending.remove(item)
                used_slots += item['slots']; used_ram += item['ram_gib']
                stats['started'] += 1
                stats['launch_order'].append(dict(index=item['index'], item_id=item['item_id'],
                                                combo=item['combo'], time=time.time()))
                stats['peak_slots'] = max(stats['peak_slots'], used_slots)
                stats['peak_ram_gib'] = max(stats['peak_ram_gib'], used_ram)
                stats['peak_jobs'] = max(stats['peak_jobs'], len(active))
            elapsed = time.time()-started
            write(args.output / 'scheduler.json', dict(stats, used_slots=used_slots,
                  used_ram_gib=used_ram, pending=len(pending), active=len(active),
                  elapsed_sec=elapsed, measured_slot_utilization=stats['slot_seconds']/max(1,elapsed*args.slots)))
            if not active:
                if pending: raise ValueError('no item fits shared resource budget')
                break
            done, _ = concurrent.futures.wait(active, timeout=5,
                       return_when=concurrent.futures.FIRST_COMPLETED)
            for future in done:
                item = active.pop(future)
                used_slots -= item['slots']; used_ram -= item['ram_gib']
                row = future.result()
                results[row['item_id']] = row
                persist(args.output, manifest, results, started)
                print('[%d/%d] %s %s %s' % (len(results), len(manifest), row['status'],
                      row['item_id'], row.get('reason', '')), flush=True)
    now=time.monotonic()
    stats['slot_seconds'] += used_slots*(now-last)
    stats['ram_gib_seconds'] += used_ram*(now-last)
    elapsed=time.time()-started
    write(args.output/'scheduler.json',dict(stats,active=0,pending=0,used_slots=0,
          used_ram_gib=0,elapsed_sec=elapsed,
          measured_slot_utilization=stats['slot_seconds']/max(1,elapsed*args.slots)))
    return results

def main(args):
    started = time.time()
    if args.output.exists(): raise ValueError('output must be new')
    args.output.mkdir(parents=True)
    for name in ('items', 'builds', 'workers', 'worker-results'):
        (args.output / name).mkdir()
    all_items, epochs = {}, {}
    # A fresh subprocess per root avoids cross-combo Python module caching.
    for combo in ORDER:
        root = args.roots / combo
        code = '''import json,sys
from pathlib import Path
sys.path.insert(0, 'scripts')
import run_pristine_o3_ubcc as pristine
import phase1_artifacts as frozen
items=pristine.items()
paths=['build/ARM/gem5.opt']+['build/bin/'+n for n in ('ubio','networksim','barrier_manager')]
paths+=sorted({i['workload'] for i in items})
source=frozen.source_snapshot()
artifacts={p:frozen.sha256(Path(p)) for p in paths}
print(json.dumps(dict(items=items,epoch=dict(status='PASS',source=source,artifacts=artifacts,
 identity=dict(source_sha256=source['sha256'],binary_sha256=frozen.digest_json(artifacts),model_sha256='not-required')))))
'''
        data = json.loads(subprocess.check_output([sys.executable, '-c', code], cwd=root, text=True))
        epochs[combo] = data['epoch']
        all_items[combo] = data['items']
        write(args.output / 'builds' / (combo + '.json'), data['epoch'])
    sys.path.insert(0, str(args.roots / 'C0/scripts'))
    import run_phase1_wrapup_matrix as matrix
    args.ram_gib = min(args.ram_gib or matrix.legacy.available_ram_gib(), matrix.legacy.available_ram_gib())
    manifest = []
    for repetition, seed in enumerate((101, 202, 303)):
        for item_index in range(64):
            for combo in ORDER:
                item = dict(all_items[combo][item_index], combo=combo, patches=PATCHES[combo],
                            repetition=repetition, seed=seed, original_index=item_index)
                item['historical_entry'] = item.get('historical_entry', item['entry'])
                item['actual_contract'] = item.get('contract', 'token-pair' if
                    item.get('monitor') == 'token' else 'legacy-exclusive' if item['tc'] == 254 else 'outer-order')
                item['item_id'] = '%s-r%d-i%02d-s%d' % (combo, repetition, item_index, seed)
                item['index'] = len(manifest)
                item = matrix.bind_identity([item], epochs[combo])[0]
                manifest.append(item)
                write(args.output / 'items' / (item['item_id'] + '.json'), item)
    assert len(manifest) == 1344
    write(args.output / 'manifest.json', manifest)
    write(args.output / 'plan.json', dict(started=started, slots=args.slots, ram_gib=args.ram_gib,
          jobs=args.jobs, seeds=[101,202,303], combo_order=ORDER, patches=PATCHES,
          build_mapping=BUILD, queue='repetition/item/combo round robin; FIFO-aged first fit'))
    results = schedule(args, manifest, started)
    checks = {}
    for combo, epoch in epochs.items():
        root = args.roots / combo
        checks[combo] = all(matrix.frozen.sha256(root / name) == sha
                            for name, sha in epoch['artifacts'].items())
        current = matrix.frozen.source_snapshot(root)
        checks[combo] = checks[combo] and current['sha256'] == epoch['source']['sha256']
    summary = persist(args.output, manifest, results, started)
    summary['final_hash_check'] = checks
    summary['finished'] = time.time()
    write(args.output / 'summary.json', summary)
    return 0 if all(checks.values()) and len(results) == 1344 else 2

if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--roots', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--slots', type=int, default=384)
    parser.add_argument('--ram-gib', type=int)
    parser.add_argument('--jobs', type=int, default=76)
    parser.add_argument('--worker', action='store_true')
    parser.add_argument('--root', type=Path)
    parser.add_argument('--item', type=Path)
    parser.add_argument('--receipt', type=Path)
    args = parser.parse_args()
    if not Path('/.dockerenv').exists(): parser.error('Docker required; no host fallback')
    raise SystemExit(worker(args) if args.worker else main(args))
