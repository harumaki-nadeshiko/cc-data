#!/usr/bin/env python3
"""Docker-only, exact eight-item TC264 rerun and immutable smoke-gate merge.

Only the runtime launcher is overlaid: closed gzip -> authenticated zstd before
the unchanged verify.py default streaming path. No DUT/verifier semantics change.
"""
import argparse
from collections import Counter
import concurrent.futures
import gzip
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'tests/e2e'))
import archive_run_logs as archive
import bounded_logs
import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as matrix
from zstd_archive import transform
from checker_watchdog import CheckerWatchdog

ITEMS = (
    'short-tc264-split-ISH-split-ISH-ordinary-2n1s-vanilla-s101',
    'short-tc264-split-ISH-split-ISH-ordinary-2n2s-vanilla-s101',
    'short-tc264-split-ISH-split-ISH-ordinary-2n2s-optimized-s101',
    'short-tc264-split-ISH-split-ISH-ordinary-8n1s-vanilla-s101',
    'short-tc264-split-ISH-split-ISH-ordinary-8n1s-optimized-s101',
    'short-tc264-wide-ISH-wide-ISH-ordinary-2n1s-vanilla-s101',
    'short-tc264-wide-ISH-wide-ISH-ordinary-2n2s-optimized-s101',
    'short-tc264-wide-ISH-wide-ISH-ordinary-8n1s-vanilla-s101',
)


def read(path):
    return json.loads(Path(path).read_text())


def process_table():
    text = subprocess.check_output(['ps', '-eo', 'pid,ppid,pgid,stat,args'], text=True)
    rows = {}
    for line in text.splitlines()[1:]:
        f = line.split(None, 4)
        if len(f) != 5:
            continue
        pid = int(f[0])
        try:
            stat = Path('/proc/%d/stat' % pid).read_text()
            birth = int(stat[stat.rindex(')') + 2:].split()[19])
        except (OSError, ValueError, IndexError):
            continue
        rows[pid] = dict(parent=int(f[1]), group=int(f[2]), state=f[3], cmd=f[4], birth=birth)
    return text, rows


def safe_stop(roots, receipt):
    """TERM producers, drain writers, TERM wrappers, drain sinks; KILL last only.

    No RSS threshold exists. Every signal has an exact PID/starttime and an
    unfiltered ps receipt. A sink is never signalled while any writer survives.
    """
    receipt = Path(receipt)
    text, table = process_table()
    owned = set(roots)
    while True:
        expanded = owned | {p for p, r in table.items() if r['parent'] in owned}
        if expanded == owned:
            break
        owned = expanded
    owned.discard(os.getpid())
    identities = {p: table[p] for p in owned if p in table}
    sinks = {p for p, r in identities.items() if 'protocol_log_sink.py' in r['cmd']}
    wrappers = {p for p, r in identities.items() if r['cmd'].split()[0].endswith(('bash', 'sh'))}
    producers = set(identities) - sinks - wrappers
    checkers = {p for p, r in identities.items() if any(name in r['cmd'] for name in
                ('verify.py', 'streaming_order_checker', 'check_streaming_order.py', 'checker_admission.py'))}
    # Include a frontend's children, but not its parent shell or the evidence
    # producers. Reading /proc in a frontend is not native decoder activity.
    while True:
        expanded = checkers | {p for p, r in identities.items() if r['parent'] in checkers}
        if expanded == checkers:
            break
        checkers = expanded
    events = []
    with receipt.open('a', buffering=1) as stream:
        stream.write(text)

        def live(targets):
            _, current = process_table()
            return {p for p in targets if p in current and
                    current[p]['birth'] == identities[p]['birth'] and
                    not current[p]['state'].startswith('Z')}

        def send(targets, sig, stage):
            stream.write(subprocess.check_output(['ps', '-eo', 'pid,args'], text=True))
            for pid in sorted(live(targets)):
                event = dict(pid=pid, starttime=identities[pid]['birth'], signal=int(sig),
                             stage=stage, cmd=identities[pid]['cmd'], monotonic=time.monotonic())
                stream.write(json.dumps(event) + '\n')
                events.append(event)
                try:
                    os.kill(pid, sig)
                except ProcessLookupError:
                    pass

        def wait(targets, seconds):
            until = time.monotonic() + seconds
            while live(targets) and time.monotonic() < until:
                time.sleep(.2)
            return live(targets)

        if checkers:
            watch = CheckerWatchdog(receipt.parent,
                float(os.environ.get('EP_CHECKER_STALL_SEC', '900')),
                float(os.environ.get('EP_CHECKER_DECODE_STALL_SEC', '900')))
            watch.observe(pids=live(checkers))
            entered = watch.last or time.monotonic()
            while live(checkers):
                watch.observe(pids=live(checkers))
                if watch.remaining(time.monotonic(), entered) <= 0:
                    stream.write(json.dumps(dict(event='checker-genuine-stall',
                        last_progress=watch.last, phase=watch.phase)) + '\n')
                    break
                time.sleep(.2)
        send(producers, signal.SIGTERM, 'producer-term')
        if wait(producers, 30):
            send(producers, signal.SIGKILL, 'producer-last-resort-after-30s-term')
            wait(producers, 10)
        # Shells normally wait for their sinks and close naturally. Only stop
        # surviving wrappers after producers have ceased writing.
        if wait(wrappers | sinks, 60):
            send(wrappers, signal.SIGTERM, 'wrapper-term-after-producers')
            if wait(wrappers, 30):
                send(wrappers, signal.SIGKILL, 'wrapper-last-resort-after-30s-term')
                wait(wrappers, 10)
        if live(producers | wrappers):
            raise RuntimeError('writers survived stop; refusing to signal evidence sinks')
        if wait(sinks, 120):
            send(sinks, signal.SIGTERM, 'sink-term-after-120s-eof-drain')
            if wait(sinks, 30):
                send(sinks, signal.SIGKILL, 'sink-last-resort-after-30s-term')
                wait(sinks, 10)
        stream.write(subprocess.check_output(['ps', '-eo', 'pid,args'], text=True))
        survivors = sorted(live(set(identities)))
    frozen.write_json(receipt.with_suffix('.json'), dict(events=events, remaining_pids=survivors))
    if survivors:
        raise RuntimeError('owned PIDs survived: ' + str(survivors))
    return events


def prepare_evidence(log):
    """Read gzip through its CRC/ISIZE footer; write and re-decode sealed zstd."""
    log = Path(log)
    receipts = []
    started = time.monotonic()
    paths = sorted(log.rglob('*.oev.gz'))
    frozen.write_json(log / 'evidence-preparation.json', dict(status='RUNNING', total=len(paths)))
    for path in paths:
        target = path.with_name(path.name[:-3] + '.zst')
        temp = target.with_name(target.name + '.tmp')
        try:
            with gzip.open(path, 'rb') as source, temp.open('wb') as destination:
                digest, size = transform(source, destination)
            with temp.open('rb') as source:
                check, check_size = transform(source, None, decompress=True)
            if (digest, size) != (check, check_size):
                raise RuntimeError('zstd round-trip mismatch: ' + str(path))
            entry = dict(raw_log_path=str(path), archive_path=str(target), sha256=digest,
                         raw_bytes=path.stat().st_size, decoded_bytes=size,
                         archive_bytes=temp.stat().st_size, lossless_verified=True,
                         gzip_decoded=True, gzip_footer_verified=True)
            temp.replace(target)
            frozen.write_json(target.with_name(target.name + '.archive.json'), entry)
            path.unlink()
            receipts.append(entry)
            frozen.write_json(log / 'evidence-preparation.json', dict(status='RUNNING',
                total=len(paths), completed=len(receipts), receipts=receipts))
        finally:
            if temp.exists():
                temp.unlink()
    frozen.write_json(log / 'evidence-preparation.json', dict(status='PASS',
        total=len(paths), completed=len(receipts), receipts=receipts,
        all_gzip_footers_verified=True, all_zstd_roundtrips_verified=True,
        elapsed_sec=round(time.monotonic() - started, 3)))


def make_launcher(output):
    source = (ROOT / 'tests/e2e/run_multi.sh').read_text()
    source = source.replace('SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"',
                            'SCRIPT_DIR="%s/tests/e2e"' % ROOT, 1)
    source = source.replace('"$ROOT_DIR/scripts/stop_logged_processes.py"',
        '"%s" --stop-exact' % Path(__file__).resolve())
    needle = '    # 7. Verify via independent verify.py\n'
    assert source.count(needle) == 1
    source = source.replace(needle, '''    _stage_receipt evidence_prepare
    python3 "''' + str(Path(__file__).resolve()) + '''" --prepare-evidence "$LOG_BASE" || return 2
''' + needle)
    source = source.replace('"$LOG_BASE/order-node${nid}.oev.gz"',
                            '"$LOG_BASE/order-node${nid}.oev.zst"')
    source = source.replace('"$LOG_BASE"/*tc${tc}_*/*.oev.gz',
                            '"$LOG_BASE"/*tc${tc}_*/*.oev.zst')
    needle = '                      --simout "${simouts[@]}" --fault-log "${faultlogs[@]}")'
    assert source.count(needle) == 1
    source = source.replace(needle,
        '                      --stream-output "$LOG_BASE/streaming" --max-rss-mib 768\n' + needle)
    path = output / 'run_multi.streaming.sh'
    path.write_text(source)
    return path


def closed_receipt(log):
    prep = read(log / 'evidence-preparation.json') if (log / 'evidence-preparation.json').exists() else {}
    return dict(gzip_footers_verified=prep.get('all_gzip_footers_verified', False),
        zstd_roundtrips_verified=prep.get('all_zstd_roundtrips_verified', False),
        evidence_files=prep.get('completed', 0), preparation=prep,
        stop_receipts={p.name: read(p) for p in log.glob('*close*.json')})


def execute(item, output, launcher, guard, barrier):
    run_id = 'tc264-r8-' + uuid.uuid4().hex[:12]
    log = output / 'runs' / run_id
    log.mkdir(parents=True)
    scratch = output / 'scratch' / run_id
    scratch.mkdir(parents=True)
    ipc = Path('/ipc') / run_id
    ipc.mkdir(parents=True)
    env = matrix.environment(item, log, run_id, ipc)
    env.update(EP_CHECKER_SCRATCH_ROOT=str(scratch), SQLITE_TMPDIR=str(scratch), TMPDIR=str(scratch),
        EP_CHECKER_STATS=str(log / 'checker-stats.json'), EP_CHECKER_JOBS='8',
        EP_CHECKER_PROGRESS=str(log / 'checker-progress.json'))
    guest = ROOT / 'build/runs' / run_id / 'tc264/m5out'
    record = dict(item, run_id=run_id, log_base=str(log), guest_output=str(guest),
        ipc_dir=str(ipc), status='RUNNING', verified=False, verify_executed=False,
        command=['bash', str(launcher), '--' + item['topo'], '264'], environment=env,
        stages_contract=['same-O3-six-instruction-precheck', 'ish', 'osh', 'sy'],
        checker='verify.py default TC264 streaming', memory_kill_enabled=False)
    frozen.write_json(log / 'order_manifest.json', record)
    frozen.write_json(log / 'matrix_item.json', record)
    guard.check(item['workload'])
    barrier.wait()
    start = time.monotonic()
    record.update(started=time.time(), started_monotonic=start)
    proc = None
    try:
        with (log / 'runner.log').open('w') as stream:
            proc = subprocess.Popen(record['command'], cwd=ROOT, env=env,
                stdout=stream, stderr=subprocess.STDOUT, start_new_session=True)
            record['runner_pid'] = proc.pid
            frozen.write_json(log / 'running.json', record)
            clock = matrix.StageBudget(start, item)
            stop_reason = None
            while proc.poll() is None:
                clock.observe(log / 'stage_receipts.jsonl')
                clock.observe_drain(log)
                phases = [json.loads(s)['phase'] for s in
                    (log / 'stage_receipts.jsonl').read_text().splitlines()] if (log / 'stage_receipts.jsonl').exists() else []
                preparing = 'evidence_prepare' in phases
                # No DUT deadline for EOF decode/checking; no memory kill.
                # The unchanged protocol watchdog governs business progress.
                if not preparing and clock.phase not in ('checker', 'checker_admission'):
                    remaining, kind = clock.remaining(time.monotonic())
                    if remaining <= 0:
                        stop_reason = kind
                if shutil.disk_usage(output).free < 32 * 2**30:
                    stop_reason = 'ERROR_RESOURCE_DISK: real disk reserve reached'
                if stop_reason:
                    record['stop_events'] = safe_stop([proc.pid], log / 'requested-close-ps.log')
                    break
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
            code = proc.wait(timeout=60)
        verification = log / 'verify_tc264.log'
        evidence = bounded_logs.verifier(verification, 264)
        watchdog = read(log / 'watchdog_tc264.json') if (log / 'watchdog_tc264.json').exists() else {}
        children = {p.stem: int(p.read_text().strip()) for p in (log / 'child_status').glob('*.exit')}
        # failure_metadata uses the launcher's actual managed-child status path.
        record.update(matrix.legacy.failure_metadata(log, 264, bool(stop_reason)))
        children = record.get('child_exit_codes', children)
        launch = read(log / 'order_manifest_tc264.json')
        keys = ('tc', 'variant', 'domain', 'rounds', 'seed', 'roles', 'threads', 'role_map',
                'expected_cpus', 'expected_homes', 'setup_cpu', 'measurement_cpu',
                'setup_cpu_model', 'measurement_cpu_model', 'final_cpu', 'final_cpu_model',
                'switches_expected')
        launch_ok = all(str(launch.get(k)) == str(item[k]) for k in keys)
        workload_ok = frozen.sha256(ROOT / 'build/runs' / run_id / 'workload.elf') == item['identity']['workload_sha256']
        stats = read(log / 'streaming/stats.json') if (log / 'streaming/stats.json').exists() else {}
        close = closed_receipt(log)
        expected_children = 1 + matrix.topology(item['topo'])[0] * (1 + matrix.topology(item['topo'])[1])
        success = (code == 0 and evidence['passed'] and stats.get('verdict') == 'PASS'
            and stats.get('archives_verified') is True and close['gzip_footers_verified']
            and close['zstd_roundtrips_verified'] and launch_ok and workload_ok
            and watchdog.get('status') in ('PASS', 'PASS_WATCHDOG')
            and len(children) == expected_children and all(v == 0 for v in children.values()))
        status = 'PASS' if success else ('ERROR' if evidence.get('tooling_error') or
            stats.get('verdict') == 'ERROR(tooling)' or str(stop_reason).startswith('ERROR') else
            'TIMEOUT' if stop_reason else 'FAIL')
        record.update(status=status, verified=success, verify_executed=verification.exists(),
            exit_code=code, inconclusive=status == 'ERROR', checker_stats=stats,
            evidence_close=close, child_exit_codes=children, watchdog_status=watchdog.get('status'),
            watchdog_business=watchdog.get('business'), observation=clock.snapshot(time.monotonic()),
            reason='verified; gzip/Z_FINISH complete; streaming PASS; clean endpoints' if success else
                (stop_reason or evidence.get('tooling_error') or stats.get('message') or
                 'exit=%s watchdog=%s children=%s launch=%s workload=%s' %
                 (code, watchdog.get('status'), children, launch_ok, workload_ok)))
        record['streaming_implementation'] = read(log / 'streaming/implementation.json') if (log / 'streaming/implementation.json').exists() else {}
        record['streaming_command'] = read(log / 'streaming/command.json') if (log / 'streaming/command.json').exists() else []
    except Exception as error:
        record.update(status='ERROR', reason=type(error).__name__ + ': ' + str(error),
                      inconclusive=True, verified=False)
        if proc is not None and proc.poll() is None:
            record['stop_events'] = safe_stop([proc.pid], log / 'exception-close-ps.log')
            proc.wait(timeout=60)
        record['evidence_close'] = closed_receipt(log)
    _, table = process_table()
    survivors = [p for p, r in table.items() if proc is not None and
                 r['group'] == proc.pid and not r['state'].startswith('Z')]
    if survivors:
        record['cleanup_events'] = safe_stop(survivors, log / 'remaining-close-ps.log')
    record.update(elapsed_sec=round(time.monotonic() - start, 3), finished=time.time(),
                  remaining_pids=[])
    guard.check(item['workload'])
    frozen.write_json(log / 'result.json', record)
    # Non-PASS truncated gzip must be archived byte-for-byte, never repaired.
    # Assign once in main; no per-thread monkey-patching.
    archive.archive_run(record)
    shutil.rmtree(scratch)
    shutil.rmtree(ipc)
    frozen.write_json(log / 'verdict.json', record)
    print('[rerun] %s %s checker=%s RSS=%s' % (record['status'], item['item_id'],
          record.get('checker_stats', {}).get('checker_time_s'),
          record.get('checker_stats', {}).get('peak_RSS_MiB')), flush=True)
    return record


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path)
    p.add_argument('--baseline', type=Path)
    p.add_argument('--streaming-five', type=Path)
    p.add_argument('--prepare-evidence', type=Path)
    p.add_argument('--stop-exact', action='store_true')
    p.add_argument('--receipt', type=Path)
    p.add_argument('pids', nargs='*', type=int)
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('Docker ubcc-dev:ubuntu20.04 required')
    if args.prepare_evidence:
        prepare_evidence(args.prepare_evidence)
        return 0
    if args.stop_exact:
        safe_stop(args.pids, args.receipt)
        return 0
    if not all((args.output, args.baseline, args.streaming_five)):
        p.error('output, baseline and streaming-five required')
    output = frozen.repo_path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    from closed_evidence import disk_directory
    disk_directory(output)
    disk_directory('/ipc')
    baseline = read(args.baseline / 'results.json')
    manifest = read(args.baseline / 'manifest.json')
    expected = {r['item_id'] for r in manifest}
    assert len(expected) == len(manifest) == len(baseline) == 93
    by_id = {r['item_id']: r for r in manifest}
    results = {r['item_id']: r for r in baseline if r['status'] == 'PASS'}
    assert len(results) == 80
    five = read(args.streaming_five / 'results.json')
    assert len(five) == 5
    for check in five:
        assert check['verdict'] == 'PASS' and check['exit_code'] == 0
        assert check['archives_verified'] and check['data_complete_correct']
        assert check['source_child_exit_codes'] and all(v == 0 for v in check['source_child_exit_codes'].values())
        assert check['closed_observation']['endpoints_closed_monotonic'] is not None
        previous = next(r for r in baseline if r['item_id'] == check['item_id'])
        row = dict(previous, status='PASS', reason='existing complete evidence: strict streaming recheck PASS',
            verified=True, verify_executed=True, exit_code=0, inconclusive=False,
            checker_stats=check, recheck_receipt=str(args.streaming_five / check['item'] / 'result.json'))
        results[row['item_id']] = row
    assert len(results) == 85 and expected - set(results) == set(ITEMS)
    protected = [args.baseline / n for n in ('results.json', 'summary.json', 'manifest.json')]
    protected += list((args.baseline / 'runs').glob('*/verdict.json'))
    protected += list(args.streaming_five.rglob('*.json'))
    before = {str(path): frozen.sha256(path) for path in protected}
    frozen.write_json(output / 'prior-receipts-hashes.json', before)
    artifacts = {name: frozen.sha256(ROOT / name) for name in
        ['build/ARM/gem5.opt', 'build/bin/ubio', 'build/bin/networksim', 'build/bin/barrier_manager',
         'build/streaming_order_checker'] + sorted({by_id[n]['workload'] for n in ITEMS})}
    epoch = dict(status='PASS', artifacts=artifacts, identity=dict(
        source_sha256=frozen.source_snapshot()['sha256'], binary_sha256=frozen.digest_json(artifacts),
        model_sha256=frozen.model_snapshot()['sha256']))
    frozen.write_json(output / 'build.json', epoch)
    items = []
    for name in ITEMS:
        item = dict(by_id[name])
        for key in ('identity', 'run_identity', 'session_id', 'checker_timeout_sec'):
            item.pop(key, None)
        assert item['rounds'] == 1000 and item['tc'] == 264 and item['seed'] == 101
        item.update(concurrency_slots=384, checker_jobs=8)
        item.update(matrix.freeze_deadline(item))
        items.append(item)
    items = matrix.bind_identity(items, epoch)
    assert sum(i['slots'] for i in items) <= 384
    frozen.write_json(output / 'manifest.json', items)
    frozen.write_json(output / 'scope.json', dict(items=list(ITEMS), jobs=8, slots=384,
        actual_slots=sum(i['slots'] for i in items), checker_jobs=8, rounds=1000,
        watchdog_sample_sec=5, watchdog_stall_sec=120, scratch_filesystem='real disk',
        four_execution_stages=['same-O3 precheck', 'ish x1000', 'osh x1000', 'sy x1000'],
        measured_rounds=3000, verifier_semantics_unchanged=True, memory_kill_enabled=False))
    launcher = make_launcher(output)
    subprocess.run(['bash', '-n', str(launcher)], check=True)
    barrier = threading.Barrier(8)
    guard = frozen.FrozenArtifacts(epoch)
    # Archive partial gzip bytes on a non-PASS without fabricating a gzip footer.
    original_archive = archive.archive_file
    def lossless_archive(path, decode_gzip=False):
        try:
            return original_archive(path, decode_gzip)
        except (EOFError, OSError) as error:
            if not decode_gzip:
                raise
            entry = original_archive(path)
            entry['gzip_decode_error'] = str(error)
            return entry
    archive.archive_file = lossless_archive
    started = time.time()
    new = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        futures = {pool.submit(execute, item, output, launcher, guard, barrier): item for item in items}
        for future in concurrent.futures.as_completed(futures):
            row = future.result()
            new[row['item_id']] = row
            results[row['item_id']] = row
            frozen.write_json(output / 'rerun-results.json', [new[n] for n in ITEMS if n in new])
            frozen.write_json(output / 'results.json', [results[n] for n in sorted(results)])
            frozen.write_json(output / 'summary.json', dict(total=93, completed=len(results),
                counts=dict(Counter(r['status'] for r in results.values())),
                rerun_completed=len(new), smoke_gate_pass=len(results) == 93 and
                all(r['status'] == 'PASS' for r in results.values()), elapsed_sec=time.time()-started))
    unchanged = all(frozen.sha256(Path(path)) == digest for path, digest in before.items())
    artifact_unchanged = all(frozen.sha256(ROOT / name) == digest for name, digest in artifacts.items())
    assert unchanged and artifact_unchanged
    starts = [r['started'] for r in new.values()]
    ends = [r['finished'] for r in new.values()]
    nonpass = [{k: row.get(k) for k in ('item_id', 'status', 'reason')} for row in results.values() if row['status'] != 'PASS']
    gate = dict(total=93, counts=dict(Counter(r['status'] for r in results.values())),
        smoke_gate_pass=not nonpass, nonpass=nonpass, rerun_count=len(new),
        all_eight_evidence_complete=all(r.get('evidence_close', {}).get('gzip_footers_verified') and
            r.get('checker_stats', {}).get('archives_verified') for r in new.values()),
        all_eight_judged=all(r.get('verify_executed') for r in new.values()),
        prior_receipts_unchanged=unchanged, artifacts_unchanged=artifact_unchanged,
        eight_concurrent=max(starts) < min(ends), launch_spread_sec=max(starts)-min(starts),
        build=artifacts, source_sha256=epoch['identity']['source_sha256'],
        output=str(output), full609_started=False, elapsed_sec=time.time()-started)
    frozen.write_json(output / 'final-gate.json', gate)
    frozen.write_json(output / 'summary.json', gate)
    print(json.dumps(gate, indent=2), flush=True)
    return int(bool(nonpass))


if __name__ == '__main__':
    raise SystemExit(main())
