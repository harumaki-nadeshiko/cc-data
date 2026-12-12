#!/usr/bin/env python3
"""Docker-only checker replay of exactly the six archived TC264 tooling errors."""
import argparse
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests/e2e'))
from closed_evidence import disk_directory
from checker_watchdog import CheckerWatchdog

ITEMS = tuple('short-tc264-%s-%s-ordinary-%s-ha-vi-s101' % (scope, scope, topo)
              for scope in ('wide-ISH', 'split-ISH') for topo in ('2n2s', '2n1s', '8n1s'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--results', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=3)
    args = parser.parse_args()
    if not Path('/.dockerenv').exists():
        parser.error('Docker ubcc-dev:ubuntu20.04 required')
    args.output.mkdir(parents=True, exist_ok=False)
    disk_directory(args.output)
    if shutil.disk_usage(args.output).free < 32 * 2**30:
        parser.error('32 GiB real-disk reserve required')
    prior = {row['item_id']: row for row in json.loads(args.results.read_text())}
    assert all(prior[item]['status'] == 'ERROR' for item in ITEMS)
    binary = Path('build/streaming_order_checker').resolve()
    (args.output / 'build.json').write_text(json.dumps(dict(
        binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
        source_sha256=hashlib.sha256(Path('tools/streaming_order_checker.cc').read_bytes()).hexdigest(),
        original_results_sha256=hashlib.sha256(args.results.read_bytes()).hexdigest(),
        checker_only=True, docker_image='ubcc-dev:ubuntu20.04'), indent=2))

    def replay(item):
        old = prior[item]
        root = args.results.parent / 'runs' / old['run_id']
        out = args.output / old['run_id']
        out.mkdir()
        manifest = root / 'order_manifest_tc264.json'
        config = json.loads(manifest.read_text())
        paths = [root / ('simout_tc264_node%d.log.zst' % n) for n in range(config['nodes'])]
        paths += sorted(root.rglob('*.oev.zst'))
        assert paths and all(p.is_file() for p in paths)
        expected_bytes = sum(json.loads(p.with_name(p.name + '.archive.json').read_text())['decoded_bytes'] for p in paths)
        cmd = [sys.executable, 'scripts/check_streaming_order.py', '--tc', '264',
               '--output', str(out), '--manifest', str(manifest), '--launch',
               '--max-rss-mib', '768'] + list(map(str, paths))
        env = dict(os.environ, EP_CHECKER_PROGRESS=str(out / 'checker-progress.json'),
                   EP_CHECKER_SCRATCH_ROOT=str(out), SQLITE_TMPDIR=str(out), TMPDIR=str(out))
        started = time.monotonic()
        watch = CheckerWatchdog(out, 900, 900)
        stalled = False
        print('START ' + item, flush=True)
        with (out / 'verify.log').open('w') as log, (out / 'progress-samples.jsonl').open('w') as samples:
            proc = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT)
            while proc.poll() is None:
                watch.observe()
                remaining = watch.remaining(time.monotonic(), started)
                samples.write(json.dumps(dict(monotonic=time.monotonic(), phase=watch.phase,
                                              last_progress=watch.last, remaining_sec=remaining)) + '\n')
                samples.flush()
                if remaining <= 0:
                    # Enumerate ownership and birth identities, signal exact PIDs.
                    from run_tc264_truncated_rerun import safe_stop
                    safe_stop([proc.pid], out / 'genuine-stall-stop.log')
                    stalled = True
                    break
                time.sleep(2)
            code = proc.wait()
        stats_path = out / 'stats.json'
        stats = json.loads(stats_path.read_text()) if stats_path.exists() else dict(
            verdict='ERROR(tooling)', message=(out / 'verify.log').read_text())
        stats.update(item_id=item, run_id=old['run_id'], exit_code=code,
                     original_status=old['status'], original_reason=old['reason'],
                     log_base=str(root), replay_output=str(out), expected_archive_decoded_bytes=expected_bytes,
                     determinate=stats.get('verdict') in ('PASS', 'FAIL'), watchdog_stalled=stalled)
        stats['archive_payload_complete'] = bool(stats.get('archives_verified') and
                                                 stats.get('decoded_bytes', 0) >= expected_bytes)
        (out / 'result.json').write_text(json.dumps(stats, indent=2))
        print(json.dumps(stats), flush=True)
        return stats

    rows = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for future in concurrent.futures.as_completed([pool.submit(replay, item) for item in ITEMS]):
            rows.append(future.result())
            rows.sort(key=lambda row: ITEMS.index(row['item_id']))
            (args.output / 'results.json').write_text(json.dumps(rows, indent=2))
    return int(not all(r['determinate'] and r['archive_payload_complete'] for r in rows))


if __name__ == '__main__':
    raise SystemExit(main())
