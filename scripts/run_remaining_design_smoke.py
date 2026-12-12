#!/usr/bin/env python3
"""Only the requested classes 1->4 + exact regression36. NEVER runs full609."""
import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import time
import threading
from smoke_resources import ResourceMonitor
import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as matrix
import run_liveness_sample as sample


def select(original, nonpass):
    by_id = {i['item_id']: i for i in original}
    classes = {s: [] for s in ('tc260-fail24', 'tc262-fail12', 'timeout6', 'tooling22', 'regression36')}
    for old in nonpass:
        name = old['item_id']
        if old['status'] == 'BLOCKED': continue
        label = ('timeout6' if old['status'] == 'TIMEOUT' else 'tooling22' if old['status'] == 'ERROR'
                 else 'tc260-fail24' if name.startswith('short-tc260-') else 'tc262-fail12')
        classes[label].append(name)
    classes['regression36'] = [i['item_id'] for i in sample.items()]
    assert {k: len(v) for k, v in classes.items()} == dict(zip(classes, (24, 12, 6, 22, 36)))
    selected = []
    for name in dict.fromkeys(n for group in classes.values() for n in group):
        item = dict(by_id[name])
        for key in ('identity', 'run_identity', 'session_id', 'checker_timeout_sec'):
            item.pop(key, None)
        assert item['arm'] in ('vanilla', 'optimized')
        assert item['rounds'] == 1000 or name.startswith('negative-')
        item.update(matrix.freeze_deadline(item))
        selected.append(item)
    assert len(selected) == 93, len(selected)
    return selected, classes


def merge_passes(sources, manifest):
    """Explicit cross-repair carry: retain old build identity, never relabel it.

    Runtime capacity is not test semantics. All workload/role/TEST-ONLY knobs,
    the frozen workload and the strict model must agree with the requested item.
    """
    expected = {i['item_id']: i for i in manifest}
    carried, audit = {}, []
    keys = ('tc', 'topo', 'arm', 'stage', 'entry', 'rounds', 'seed', 'threads',
            'variant', 'domain', 'monitor', 'roles', 'role_map', 'llsc_mode',
            'contract', 'cpu_model', 'setup_cpu_model', 'measurement_cpu_model',
            'final_cpu_model', 'switches_expected', 'expected_cpus', 'expected_homes')
    for source in sources:
        source = frozen.repo_path(source)
        paths = ([source / 'results.json'] if (source / 'results.json').exists() else [])
        paths += sorted((source / 'runs').glob('*/result.json'))
        paths += sorted((source / 'runs').glob('*/verdict.json'))
        for path in paths:
            data = json.loads(path.read_text())
            for row in data if isinstance(data, list) else [data]:
                item = expected.get(row.get('item_id'))
                if item is None or row.get('status') != 'PASS':
                    continue
                identity = row.get('identity', {})
                valid = (row.get('verified') is True and row.get('verify_executed') is True
                    and row.get('exit_code') == 0 and not row.get('inconclusive')
                    and row.get('watchdog_status') in ('PASS', 'PASS_WATCHDOG')
                    and all(row.get(k) == item.get(k) for k in keys)
                    and identity.get('workload_sha256') == item['identity']['workload_sha256']
                    and identity.get('model_sha256') == item['identity']['model_sha256']
                    and all(code == 0 for code in row.get('child_exit_codes', {}).values())
                    and not row.get('first_protocol_failure'))
                audit.append(dict(item_id=row['item_id'], receipt=str(path), accepted=valid))
                if valid:
                    carried[row['item_id']] = dict(row, resumed_from=str(source),
                        resume_receipt=str(path), historical_identity_preserved=True)
    return carried, audit


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--original', type=Path, required=True)
    p.add_argument('--nonpass', type=Path, default=Path('reports/closed_checker_nonpass_20261101.tsv'))
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--slots', type=int, default=464)
    p.add_argument('--jobs', type=int, default=76)
    p.add_argument('--checker-jobs', type=int, default=32)
    p.add_argument('--resume-from', type=Path, action='append', default=[])
    p.add_argument('--scratch-root', type=Path, default=Path('/scratch'))
    p.add_argument('--ram-gib', type=int, default=680)
    p.add_argument('--disk-reserve-gib', type=int, default=32)
    args = p.parse_args()
    if not Path('/.dockerenv').exists(): p.error('Docker ubcc-dev:ubuntu20.04 required')
    if not 17 <= args.slots <= 512: p.error('slots must be 17..512')
    if min(args.jobs, args.checker_jobs) < 1: p.error('jobs must be positive')
    original = json.loads((args.original / 'manifest.json').read_text())
    with args.nonpass.open() as stream: nonpass = list(csv.DictReader(stream, delimiter='\t'))
    selected, classes = select(original, nonpass)
    output = frozen.repo_path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    for item in selected:
        item['concurrency_slots'] = args.slots
        item['checker_jobs'] = args.checker_jobs
    names = ['build/ARM/gem5.opt'] + ['build/bin/' + n for n in ('ubio', 'networksim', 'barrier_manager')]
    names += sorted({i['workload'] for i in selected})
    artifacts = {n: frozen.sha256(frozen.ROOT / n) for n in names}
    source = frozen.source_snapshot()
    epoch = dict(status='PASS', source=source, artifacts=artifacts, identity=dict(
        source_sha256=source['sha256'], binary_sha256=frozen.digest_json(artifacts),
        model_sha256=frozen.model_snapshot()['sha256']))
    frozen.write_json(output / 'build.json', epoch)
    frozen.write_json(output / 'scope.json', dict(classes=classes, full609_forbidden=True))
    manifest = matrix.bind_identity(selected, epoch)
    frozen.write_json(output / 'manifest.json', manifest)
    args.archive_logs = True
    args.stop_on_fail = True
    args.stop_event = threading.Event()
    args.ram_gib = min(args.ram_gib, matrix.legacy.available_ram_gib())
    args.disk_guard = matrix.DiskAdmission(output, args.disk_reserve_gib * 2**30)
    started = time.time()
    results, resume_audit = merge_passes(args.resume_from, manifest)
    resumed = len(results)
    frozen.write_json(output / 'resume-manifest.json', dict(skipped_pass=resumed,
        remaining=len(manifest)-resumed, sources=list(map(str, args.resume_from)),
        receipts=resume_audit, mixed_build_identities=True,
        rule='historical strict PASS retained under original identity; same workload/model/semantics'))
    def persist():
        groups = {}
        for label, ids in classes.items():
            groups[label] = dict(total=len(ids), counts=dict(Counter(results[n]['status'] if n in results else 'PENDING' for n in ids)),
                nonpass=[{k: results[n].get(k) for k in ('item_id', 'status', 'reason', 'log_base')} for n in ids
                         if n in results and results[n]['status'] != 'PASS'])
        frozen.write_json(output / 'results.json', list(results.values()))
        with (output / 'results.tsv').open('w') as stream:
            writer = csv.DictWriter(stream, fieldnames=('item_id', 'status', 'reason', 'resumed_from'),
                                    delimiter='\t', extrasaction='ignore')
            writer.writeheader(); writer.writerows(results.values())
        frozen.write_json(output / 'summary.json', dict(total=len(manifest), completed=len(results),
            counts=dict(Counter(r['status'] for r in results.values())), classes=groups,
            skipped_prior_pass=resumed, newly_completed=len(results)-resumed,
            elapsed_sec=time.time()-started, full609_started=False,
            smoke_gate_pass=len(results)==len(manifest) and all(r['status']=='PASS' for r in results.values())))
    persist()
    # Prior determinate PASS includes the old failing item. No serial preflight.
    with ResourceMonitor(output, args):
        for row in matrix.schedule(manifest, args, output, frozen.FrozenArtifacts(epoch), carried=results,
                telemetry=lambda stats: frozen.write_json(output / 'scheduler.json', stats)):
            results[row['item_id']] = row
            persist()
            print('[smoke %d/%d] %s %s %s' % (len(results), len(manifest), row['status'], row['item_id'], row['reason']), flush=True)
    for name, digest in artifacts.items():
        if frozen.sha256(frozen.ROOT / name) != digest: raise RuntimeError('artifact changed: ' + name)
    if frozen.source_snapshot()['sha256'] != source['sha256']: raise RuntimeError('source changed during smoke')
    frozen.write_json(output / 'final-hash-check.json', dict(status='PASS'))
    return int(len(results) != 93 or any(r['status'] != 'PASS' for r in results.values()))


if __name__ == '__main__': raise SystemExit(main())
