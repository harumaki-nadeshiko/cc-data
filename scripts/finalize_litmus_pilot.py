#!/usr/bin/env python3
"""Finish lossless retention for a litmus pilot output.

The live pilot archives PASS immediately and non-PASS after all simulations.
A timed-out run can leave an unterminated gzip member; archive_run_logs now
falls back to archiving the raw gzip bytes in zstd.  This helper re-runs
retention for rows that did not get a policy, then refreshes summary/csv.
"""
import argparse
import csv
import json
import os
import sys
import time
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import archive_run_logs as archive
import phase1_artifacts as frozen


COLUMNS = ('item_id', 'tc', 'topo', 'arm', 'variant', 'status', 'elapsed_sec',
           'simulation_sec', 'checker_time_sec', 'observed_iterations',
           'completed_100k', 'output_bytes_before_archive',
           'output_bytes_after_archive', 'evidence_bytes', 'retention_policy',
           'reason', 'log_base')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--limit', type=int)
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('Docker ubcc-dev:ubuntu20.04 required; no host fallback')
    output = frozen.repo_path(args.output)
    results_path = output / 'results.json'
    records = json.loads(results_path.read_text())
    pending = [row for row in records if not row.get('retention_policy')]
    if args.limit:
        pending = pending[:args.limit]
    new_retention = 0.0
    for index, row in enumerate(pending, 1):
        started = time.monotonic()
        try:
            archive.archive_run(row)
            row['archive_error'] = None
        except Exception as error:
            row['archive_error'] = '%s: %s' % (type(error).__name__, error)
        row['retention_sec'] = round(time.monotonic() - started, 3)
        new_retention += row['retention_sec']
        log = Path(row['log_base'])
        frozen.write_json(log / 'result.json', row)
        frozen.write_json(log / 'verdict.json', row)
        print('[retain %d/%d] %s %s policy=%s' % (
            index, len(pending), row.get('status'), row['item_id'],
            row.get('retention_policy')), flush=True)
    frozen.write_json(results_path, records)
    summary_path = output / 'summary.json'
    summary = json.loads(summary_path.read_text())
    summary['counts'] = {str(key): value for key, value in
                          Counter(row.get('status') for row in records).items()}
    summary['retention'] = {str(key): value for key, value in
                            Counter(row.get('retention_policy') for row in records).items()}
    summary['retention_sec_total'] = round(
        sum(row.get('retention_sec') or 0 for row in records), 3)
    summary['wall_sec'] = round(summary.get('wall_sec', 0) + new_retention, 3)
    summary['wall_hours'] = round(summary['wall_sec'] / 3600.0, 3)
    state = os.statvfs(output)
    free_after = state.f_bavail * state.f_frsize
    summary['free_after'] = free_after
    summary['disk_used_delta'] = summary.get('free_before', free_after) - free_after
    frozen.write_json(summary_path, summary)
    temp = output / 'results.csv.tmp'
    with temp.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(records)
    temp.replace(output / 'results.csv')
    print(json.dumps({k: summary.get(k) for k in (
        'counts', 'retention', 'wall_sec', 'free_before', 'free_after',
        'disk_used_delta', 'peak_output_bytes')}, indent=2), flush=True)
    return 0 if not any(row.get('archive_error') for row in records) else 1


if __name__ == '__main__':
    sys.exit(main())
