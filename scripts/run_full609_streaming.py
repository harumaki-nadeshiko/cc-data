#!/usr/bin/env python3
"""Exact historical 609-item accounting, current UBCC binaries, Docker only.

Runtime overlays only: authenticated closed evidence and producer-first graceful
cleanup. The DUT, workload, verifier and protocol watchdog are never modified.
"""
import argparse
from collections import Counter
import csv
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

import archive_run_logs as archive
import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as original_matrix
import run_tc264_truncated_rerun as closed
from smoke_resources import ResourceMonitor

EXPECTED = {
    'build/ARM/gem5.opt': '1b05ad6d567e92a7ef049a6537d3ef1005173c0c0dd51f7258c77574730f30be',
    'build/bin/ubio': '3d690155935bd57a9a594c78494470e2cce622d9a2b272118f36dd4c07ba308c',
    'build/streaming_order_checker': '517e6254dc9943b2eed0e62932c343c67ca32cc4db9afe40ca6e467fc49a4b7b',
}
STATES = ('PASS', 'FAIL', 'TIMEOUT', 'ERROR', 'BLOCKED')


def counts(rows, field='status'):
    c = Counter(r.get(field, r['status']) for r in rows)
    return {s: c[s] for s in STATES}


class Monitor(ResourceMonitor):
    def sample(self):
        super().sample()
        checkers = 0
        native = 0
        for root in Path('/proc').iterdir():
            if not root.name.isdigit():
                continue
            try:
                argv = (root / 'cmdline').read_bytes().split(b'\0')
                checkers += any(a.endswith(b'/verify.py') for a in argv)
                native += bool(argv and argv[0].endswith(b'/streaming_order_checker'))
            except OSError:
                pass
        self.peaks['peak_checker_jobs'] = max(self.peaks.get('peak_checker_jobs', 0), checkers)
        self.peaks['peak_native_checker_jobs'] = max(self.peaks.get('peak_native_checker_jobs', 0), native)
        self.peaks['latest'].update(active_checker_jobs=checkers, active_native_checker_jobs=native)
        frozen.write_json(self.output / 'resources.json', self.peaks)


def runtime_matrix(output, launcher):
    source = Path(original_matrix.__file__).read_text()
    needle = "cmd = ['bash', 'tests/e2e/run_multi.sh', '--' + item['topo'], str(item['tc'])]"
    assert source.count(needle) == 1
    source = source.replace(needle, "cmd = ['bash', %r, '--' + item['topo'], str(item['tc'])]" % str(launcher))
    needle = "supervised = [sys.executable, str(ROOT / 'scripts/run_supervisor.py'), '--output', str(log), '--'] + cmd"
    assert source.count(needle) == 1
    source = source.replace(needle, 'supervised = cmd  # launcher owns exact PID cleanup; preserve evidence sinks')
    # The runtime module lives in logs; retain the repository root for imports.
    path = output / 'matrix_runtime.py'
    path.write_text(source)
    spec = importlib.util.spec_from_file_location('full609_matrix_runtime', path)
    matrix = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(matrix)

    def graceful_stop(proc, log):
        # A stop request is not permission to kill a working EOF checker.
        # Revalidate inactivity immediately before invoking exact-PID cleanup.
        item_path = log / 'matrix_item.json'
        item = json.loads(item_path.read_text()) if item_path.exists() else dict(timeout_sec=1)
        clock = matrix.StageBudget(time.monotonic(), item)
        while proc.poll() is None:
            clock.observe(log / 'stage_receipts.jsonl')
            clock.observe_drain(log)
            if clock.phase not in ('checker', 'checker_admission') or clock.remaining(time.monotonic())[0] <= 0:
                break
            time.sleep(1)
        if proc.poll() is not None:
            return dict(stopped_pids=[], remaining_pids=[], cleanup_error=None)
        events = closed.safe_stop([proc.pid], log / 'campaign-graceful-stop.log')
        proc.wait(timeout=60)
        return dict(stopped_pids=sorted({e['pid'] for e in events}), remaining_pids=[],
                    stop_events=events, cleanup_error=None)

    matrix.stop_process = graceful_stop
    base = matrix.StageBudget

    class PreparationBudget(base):
        def observe(self, path):
            super().observe(path)
            if path.exists():
                events = [json.loads(line) for line in path.read_text().splitlines()]
                if events and events[-1]['phase'] == 'evidence_prepare':
                    # Compression/EOF authentication is tooling, not simulation.
                    self.phase = 'checker_admission'
                    self.entered = events[-1]['monotonic']

    matrix.StageBudget = PreparationBudget
    original_archive = archive.archive_file

    def lossless_archive(path, decode_gzip=False):
        try:
            return original_archive(path, decode_gzip)
        except (EOFError, OSError) as error:
            if not decode_gzip:
                raise
            receipt = original_archive(path)
            receipt['gzip_decode_error'] = str(error)
            return receipt

    archive.archive_file = lossless_archive

    def retain(row):
        log = Path(row['log_base'])
        row['raw_status'], row['raw_reason'] = row['status'], row['reason']
        row['evidence_close'] = closed.closed_receipt(log)
        for name in ('implementation', 'command'):
            path = log / 'streaming' / (name + '.json')
            if path.exists():
                row['streaming_' + name] = json.loads(path.read_text())
        if row['status'] == 'PASS' and row['tc'] in (260, 264):
            stats = row.get('checker_stats', {})
            valid = (stats.get('verdict') == 'PASS' and stats.get('archives_verified') is True
                     and row['evidence_close']['gzip_footers_verified']
                     and row['evidence_close']['zstd_roundtrips_verified']
                     and row.get('streaming_implementation', {}).get('binary_sha256') ==
                         EXPECTED['build/streaming_order_checker'])
            if not valid:
                row.update(status='ERROR', verified=False, inconclusive=True,
                           reason='ERROR(tooling): missing authenticated streaming/EOF closure receipt')
        if row['status'] != 'PASS':
            row['exact_reason'] = (row.get('fatal_message') or
                (row.get('verifier_failures') or [None])[0] or row['reason'])
        archive.archive_run(row)
        # Each run owns its scratch and its immutable workload copy.
        shutil.rmtree(output / 'scratch' / row['run_id'], ignore_errors=True)
        if row['status'] == 'PASS':
            runroot = frozen.ROOT / 'build/runs' / row['run_id']
            shutil.rmtree(runroot, ignore_errors=True)
        ipc = Path(row['ipc_dir'])
        if ipc.exists():
            shutil.rmtree(ipc)
        frozen.write_json(log / 'verdict.json', row)

    matrix.archive_run = retain
    return matrix


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--original', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--slots', type=int, default=464)
    p.add_argument('--jobs', type=int, default=96)
    p.add_argument('--checker-jobs', type=int, default=96)
    p.add_argument('--ram-gib', type=int, default=700)
    p.add_argument('--disk-reserve-gib', type=int, default=40)
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('Docker ubcc-dev:ubuntu20.04 required')
    output = frozen.repo_path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    args.scratch_root = output / 'scratch'
    args.scratch_root.mkdir()
    from closed_evidence import disk_directory
    disk_directory(output)
    disk_directory(args.scratch_root)
    # Transport sockets only use /dev/shm. Every log/SQLite/temp file is XFS.
    original_path = args.original / 'manifest.json'
    original = json.loads(original_path.read_text())
    assert len(original) == len({i['item_id'] for i in original}) == 609
    artifacts = {name: frozen.sha256(frozen.ROOT / name) for name in
        list(EXPECTED) + ['build/bin/networksim', 'build/bin/barrier_manager'] +
        sorted({i['workload'] for i in original if i['arm'] != 'ha-vi' and i['tc'] != 254})}
    assert all(artifacts[n] == digest for n, digest in EXPECTED.items()), artifacts
    source = frozen.source_snapshot()
    epoch = dict(status='PASS', artifacts=artifacts, source=source, identity=dict(
        source_sha256=source['sha256'], binary_sha256=frozen.digest_json(artifacts),
        model_sha256=frozen.model_snapshot()['sha256']))
    frozen.write_json(output / 'build.json', epoch)
    launcher = closed.make_launcher(output)
    subprocess.run(['bash', '-n', str(launcher)], check=True)
    matrix = runtime_matrix(output, launcher)
    selected, results = [], {}
    for old in original:
        item = dict(old)
        if item['arm'] == 'ha-vi' or item['tc'] == 254:
            reason = ('UBCC-only full609; HA arm out of scope, not executed' if item['arm'] == 'ha-vi'
                      else 'TC254 lifecycle workload/launch contract not implemented')
            results[item['item_id']] = dict(matrix.blocked(item, [], reason), raw_status='BLOCKED')
            continue
        assert item.get('status') != 'BLOCKED', item
        for name in ('identity', 'run_identity', 'session_id', 'checker_timeout_sec'):
            item.pop(name, None)
        item.update(concurrency_slots=args.slots, checker_jobs=args.checker_jobs)
        item.update(matrix.freeze_deadline(item))
        assert item['watchdog_sample_sec'] == 5 and item['watchdog_stall_sec'] == 120
        selected.append(item)
    assert len(selected) == 359 and len(results) == 250
    runnable = matrix.bind_identity(selected, epoch)
    all_items = {i['item_id']: i for i in runnable}
    all_items.update(results)
    manifest = [all_items[i['item_id']] for i in original]
    frozen.write_json(output / 'manifest.json', manifest)
    frozen.write_json(output / 'scope.json', dict(total=609, executed=359, blocked=250,
        prior_passes_reused=0, item_set_identical=True,
        original_manifest=str(original_path), original_manifest_sha256=frozen.sha256(original_path),
        original_item_ids_sha256=frozen.digest_json(sorted(all_items)),
        slots=args.slots, jobs=args.jobs, checker_jobs=args.checker_jobs,
        watchdog_sample_sec=5, watchdog_stall_sec=120, cpu_quota=450,
        checker='verify.py default TC260/264 streaming; no full-history',
        memory_kill_enabled=False, scratch=str(args.scratch_root), scratch_filesystem='real disk'))
    args.archive_logs = True
    args.stop_on_fail = False
    args.ram_gib = min(args.ram_gib, matrix.legacy.available_ram_gib())
    args.disk_guard = matrix.DiskAdmission(output, args.disk_reserve_gib * 2**30)
    started = time.time()

    def persist(final=False):
        rows = [results[i['item_id']] for i in original if i['item_id'] in results]
        frozen.write_json(output / 'results.json', rows)
        summary = dict(total=609, completed=len(rows), executed_completed=len(rows)-250,
            counts=counts(rows), raw_counts=counts(rows, 'raw_status'),
            failing_set=[{k: r.get(k) for k in ('item_id', 'status', 'reason', 'exact_reason', 'log_base')}
                         for r in rows if r['status'] not in ('PASS', 'BLOCKED')],
            blocked_classes=dict(Counter(r['reason'] for r in rows if r['status'] == 'BLOCKED')),
            by_tc={str(tc): counts([r for r in rows if r['tc'] == tc]) for tc in sorted({i['tc'] for i in original})},
            started=started, finished=time.time() if final else None, elapsed_sec=time.time()-started,
            ubcc_executed_subset_fully_green=len(rows)==609 and counts(rows)['PASS']==359,
            final=final, prior_passes_reused=0)
        frozen.write_json(output / 'summary.json', summary)
        with (output / 'results.tsv').open('w') as stream:
            writer = csv.DictWriter(stream, fieldnames=('item_id', 'status', 'raw_status', 'reason',
                                   'exact_reason', 'log_base'), delimiter='\t', extrasaction='ignore')
            writer.writeheader()
            writer.writerows(rows)

    persist()
    with Monitor(output, args):
        for row in matrix.schedule(runnable, args, output, frozen.FrozenArtifacts(epoch),
                telemetry=lambda stats: frozen.write_json(output / 'scheduler.json', stats)):
            results[row['item_id']] = row
            persist()
            print('[full609 %d/609] %s %s %s' %
                  (len(results), row['status'], row['item_id'], row['reason']), flush=True)
    assert len(results) == 609
    assert all(frozen.sha256(frozen.ROOT / n) == digest for n, digest in artifacts.items())
    assert frozen.source_snapshot()['sha256'] == source['sha256']
    assert frozen.sha256(original_path) == json.loads((output / 'scope.json').read_text())['original_manifest_sha256']
    frozen.write_json(output / 'final-hash-check.json', dict(status='PASS', artifacts_unchanged=True,
        source_unchanged=True, original_manifest_unchanged=True, finished=time.time()))
    persist(final=True)
    return int(any(r['status'] not in ('PASS', 'BLOCKED') for r in results.values()))


if __name__ == '__main__':
    raise SystemExit(main())
