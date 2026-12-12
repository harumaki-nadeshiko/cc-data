#!/usr/bin/env python3
"""Docker-only: exact sample36, then original609 iff every sample item passes."""
import argparse
from collections import Counter
import json
from pathlib import Path
import time

import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as matrix
import run_liveness_sample as sample


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--original', type=Path, required=True)
    p.add_argument('--slots', type=int, default=384)
    p.add_argument('--jobs', type=int, default=48)
    p.add_argument('--ram-gib', type=int, default=680)
    p.add_argument('--sample-receipt', type=Path,
                   help='run full only after validating an existing exact sample36 PASS receipt')
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('Docker ubcc-dev:ubuntu20.04 required')
    if not 17 <= args.slots <= 384:
        p.error('weighted slots must be 17..384')
    output = frozen.repo_path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    original = json.loads((args.original / 'manifest.json').read_text())
    assert len(original) == 609 and len({i['item_id'] for i in original}) == 609
    selected = sample.items()
    if args.sample_receipt:
        receipt = json.loads((args.sample_receipt / 'results.json').read_text())
        assert len(receipt) == 36 and all(r['status'] == 'PASS' and r['verified'] for r in receipt)
        assert {r['item_id'] for r in receipt} == {i['item_id'] for i in selected}
        assert json.loads((args.sample_receipt / 'final-hash-check.json').read_text())['status'] == 'PASS'
    names = ['build/ARM/gem5.opt'] + ['build/bin/' + n for n in ('ubio', 'networksim', 'barrier_manager')]
    names += sorted({i['workload'] for i in selected + original if i.get('workload') and i.get('status') != 'BLOCKED'})
    artifacts = {n: frozen.sha256(frozen.ROOT / n) for n in names}
    source = frozen.source_snapshot()
    epoch = dict(status='PASS', source=source, artifacts=artifacts, identity=dict(
        source_sha256=source['sha256'], binary_sha256=frozen.digest_json(artifacts),
        model_sha256=frozen.model_snapshot()['sha256']))
    frozen.write_json(output / 'build.json', epoch)
    if args.sample_receipt:
        previous = json.loads((args.sample_receipt.parent / 'build.json').read_text())
        assert previous['artifacts'] == artifacts, 'full must use the exact sample binaries'
        # Only this admission/continuation driver may differ. All checker and
        # DUT source hashes remain equal to the completed sample receipt.
        changed = {name for name in set(source['files']) | set(previous['source']['files'])
                   if source['files'].get(name) != previous['source']['files'].get(name)}
        assert changed <= {'scripts/run_closed_checker_retest.py'}, changed
        frozen.write_json(output / 'sample-gate.json', dict(status='PASS',
            receipt=str(args.sample_receipt), changed_admission_files=sorted(changed)))
    args.ram_gib = min(args.ram_gib, matrix.legacy.available_ram_gib())
    args.archive_logs = True
    for label, items in (('sample36', selected), ('full609', original)):
        if args.sample_receipt and label == 'sample36':
            continue
        root = output / label
        root.mkdir()
        args.disk_guard = matrix.DiskAdmission(root, 40 * 2**30)
        runnable, results = [], []
        for old in items:
            item = dict(old)
            if item.get('status') == 'BLOCKED':
                results.append(item)
                continue
            if item['arm'] == 'ha-vi':
                results.append(matrix.blocked(item, [], 'UBCC-only retest; original HA regression item retained, not executed'))
                continue
            for name in ('identity', 'run_identity', 'session_id', 'checker_timeout_sec'):
                item.pop(name, None)
            item.update(matrix.freeze_deadline(item))
            assert item['arm'] in ('vanilla', 'optimized')
            assert item['watchdog_sample_sec'] == 5 and item['watchdog_stall_sec'] == 120
            runnable.append(item)
        manifest = matrix.bind_identity(runnable, epoch)
        frozen.write_json(root / 'manifest.json', manifest + results)
        started = time.time()
        def persist():
            frozen.write_json(root / 'results.json', results)
            frozen.write_json(root / 'summary.json', dict(total=len(items), completed=len(results),
                counts=dict(Counter(r['status'] for r in results)), elapsed_sec=time.time() - started,
                failing_set=[{k: r.get(k) for k in ('item_id', 'status', 'reason', 'log_base')}
                             for r in results if r['status'] not in ('PASS', 'BLOCKED')],
                max_checker_sec=max((r.get('checker_stats', {}).get('elapsed_sec', 0) for r in results), default=0),
                max_checker_rss_kib=max((r.get('checker_stats', {}).get('peak_rss_kib', 0) for r in results), default=0)))
        persist()
        for row in matrix.schedule(manifest, args, root, frozen.FrozenArtifacts(epoch),
                telemetry=lambda stats: frozen.write_json(root / 'scheduler.json', stats)):
            results.append(row)
            persist()
            print('[%s %d/%d] %s %s %s' % (label, len(results), len(items), row['status'], row['item_id'], row['reason']), flush=True)
        for name in artifacts:
            if frozen.sha256(frozen.ROOT / name) != artifacts[name]:
                raise RuntimeError('artifact changed: ' + name)
        if frozen.source_snapshot()['sha256'] != source['sha256']:
            raise RuntimeError('source changed during retest')
        frozen.write_json(root / 'final-hash-check.json', dict(status='PASS', finished=time.time()))
        if label == 'sample36' and (len(results) != 36 or any(r['status'] != 'PASS' for r in results)):
            frozen.write_json(output / 'full-not-run.json', dict(reason='sample not 36/36 PASS'))
            return 1
        if label == 'full609' and any(r['status'] not in ('PASS', 'BLOCKED') for r in results):
            return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
