#!/usr/bin/env python3
"""Audit one frozen Phase1 campaign; never synthesize missing run results."""
import argparse
import collections
import hashlib
import json
from pathlib import Path
import time


def load(path):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def digest(path):
    value = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            value.update(block)
    return value.hexdigest()


def records(value):
    if isinstance(value, list):
        return [row for row in value if isinstance(row, dict)]
    if isinstance(value, dict):
        for field in ('results', 'items', 'manifest'):
            if isinstance(value.get(field), list):
                return records(value[field])
        if 'item_id' in value:
            return [value]
    return []


def audit(output, root):
    manifest = records(load(output / 'manifest.json'))
    results = records(load(output / 'results.json'))
    # Durable per-run records can be newer than aggregate files after a crash.
    by_id = {row['item_id']: row for row in results if row.get('item_id')}
    for path in list(output.glob('*/result.json')) + list(output.glob('runs/*/result.json')):
        for row in records(load(path)):
            if row.get('item_id'):
                by_id[row['item_id']] = row
    results = list(by_id.values())
    watchdog = collections.Counter()
    pending_examples = []
    logical_progress = 0
    children = collections.Counter()
    missing_watchdog = []
    for row in results:
        folder = Path(row.get('log_base', output / row.get('run_id', 'missing')))
        if not folder.is_absolute():
            folder = root / folder
        if row.get('status') in ('BLOCKED', 'PENDING', 'SKIP', 'SKIPPED'):
            continue
        paths = list(folder.glob('watchdog_tc*.json'))
        if not paths:
            missing_watchdog.append(row['item_id'])
        for path in paths:
            state = load(path) or {}
            status = state.get('status', 'INVALID_JSON')
            watchdog[status] += 1
            logical_progress += int(state.get('business', 0))
            if status != 'PASS_WATCHDOG':
                pending_examples.append(dict(item_id=row['item_id'], status=status,
                                             pending=state.get('pending'),
                                             oldest=state.get('oldest')))
        for path in folder.glob('child_status*/*.exit'):
            children[path.read_text().strip()] += 1
    counts = collections.Counter(row.get('status', 'UNKNOWN') for row in results)
    stage_counts = {}
    for row in results:
        stage = row.get('stage', row.get('phase', row.get('group', 'unknown')))
        stage_counts.setdefault(stage, collections.Counter())[row.get('status', 'UNKNOWN')] += 1
    binary_hashes = {}
    for relative in ('build/ARM/gem5.opt', 'build/bin/ubio', 'build/bin/networksim',
                     'build/bin/barrier_manager'):
        path = root / relative
        if path.is_file():
            binary_hashes[relative] = digest(path)
    failing = [dict(item_id=row.get('item_id'), status=row.get('status'),
                    reason=row.get('reason', 'missing failure reason'),
                    log_base=row.get('log_base'))
               for row in results if row.get('status') != 'PASS']
    expected_ids = {row['item_id'] for row in manifest if row.get('item_id')}
    missing = sorted(expected_ids - set(by_id))
    unknown = sorted(set(by_id) - expected_ids) if expected_ids else []
    receipt = load(root / 'build/m1/epoch.json')
    run_plan = load(output / 'plan.json') or {}
    start = run_plan.get('started_unix', run_plan.get('start_unix', run_plan.get('started')))
    finish = run_plan.get('finished_unix', run_plan.get('end_unix', run_plan.get('finished')))
    wall = round((finish or time.time()) - start, 3) if isinstance(start, (int, float)) else None
    resource_measurements = load(output / 'resources.json')
    scheduler_measurements = load(output / 'scheduler.json')
    return dict(output=str(output), expected=len(manifest), completed=len(results),
                counts=dict(counts), stages={k: dict(v) for k, v in stage_counts.items()},
                missing_items=missing, unknown_items=unknown, failing_set=failing,
                watchdog=dict(counts=dict(watchdog), missing=missing_watchdog,
                              logical_completions=logical_progress,
                              failure_obligations=pending_examples),
                child_exit_codes=dict(children), binary_sha256=binary_hashes,
                build_receipt=receipt, resource_plan=run_plan,
                measured_resources=resource_measurements, scheduler=scheduler_measurements,
                wall_sec=wall,
                phase1_complete=(len(manifest) == 3396 and len(results) == 3396 and
                                 counts == {'PASS': 3396} and not missing and not unknown and
                                 not missing_watchdog and
                                 all(k in ('PASS_WATCHDOG', 'PASS') for k in watchdog)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    if not Path('/.dockerenv').is_file():
        parser.error('audit executes inside Docker ubcc-dev:ubuntu20.04 only')
    result = audit(args.output.resolve(), args.root.resolve())
    target = args.output / 'phase1-audit.json'
    temporary = target.with_suffix('.json.tmp')
    temporary.write_text(json.dumps(result, indent=2, ensure_ascii=False) + '\n')
    temporary.replace(target)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if result['phase1_complete'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
