#!/usr/bin/env python3
"""Docker-only serial archived-evidence replay; real-disk temps, proc VmHWM."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from zstd_archive import transform

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests/e2e'))
from closed_evidence import disk_directory

ITEMS = (
    'p1-aa51246078e0f94c4017-b7e9ac93cb',
    'p1-fd39f72cfc2f111eceac-ba99337e9c',
    'p1-2d0e52d19343cb3b6d22-9bfdeb9c2a',
    'p1-f1d8920aa0162c88031c-d4230f2f7d',
    'p1-1545de46c8918039df5a-5f6948d919',
)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runs', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--max-rss-mib', type=int, default=768)
    p.add_argument('--item', choices=ITEMS, action='append')
    p.add_argument('--keep-decoded', action='store_true', help='retain verified real-disk decode for independent audits')
    p.add_argument('--reuse-decoded', action='store_true', help='reuse complete SHA-verified decode from an earlier attempt')
    p.add_argument('--reuse-spool', action='store_true', help='reuse completed, committed evidence spool')
    args = p.parse_args()
    assert Path('/.dockerenv').exists(), 'Docker required'
    args.output.mkdir(parents=True, exist_ok=True)
    disk_directory(args.output)
    results = []
    for item in args.item or ITEMS:
        root = args.runs / item
        out = args.output / item
        out.mkdir(exist_ok=True)
        # Interrupted decompression/checker attempts are disposable; archives
        # and receipts are never changed. Only this driver's own temps qualify.
        if args.reuse_decoded and not (out / 'decoded').exists():
            for stale in out.glob('decoded-*'):
                if list(stale.glob('order-node*.oev')):
                    stale.rename(out / 'decoded')
                    break
        for stale in out.glob('decoded-*'):
            shutil.rmtree(stale)
        prior = json.loads((root / 'summary.json').read_text())
        row = dict(run_id=item, item_id=prior['item_id'], prior_verdict=prior['status'],
                   prior_reason=prior['reason'], max_as_mib=args.max_rss_mib)
        print('START ' + item, flush=True)
        try:
            from contextlib import nullcontext
            retained = out / 'decoded'
            context = nullcontext(str(retained)) if args.reuse_decoded and retained.exists() else tempfile.TemporaryDirectory(prefix='decoded-', dir=out)
            with context as tmp:
                tmp = Path(tmp)
                spools = list(tmp.glob('order-check-*'))
                if not args.reuse_spool:
                    for stale in spools:
                        shutil.rmtree(stale)
                env = dict(os.environ, TMPDIR=str(tmp.resolve()), SQLITE_TMPDIR=str(tmp.resolve()),
                    EP_CHECKER_SCRATCH_ROOT=str(tmp.resolve()), EP_ORDER_EVIDENCE_ROOT=str(tmp.resolve()),
                    EP_CHECKER_STATS=str((out / 'stats.json').resolve()),
                    EP_CHECKER_PROGRESS=str((out / 'progress.json').resolve()),
                    EP_CHECKER_REJECT=str((out / 'reject.json').resolve()),
                    EP_CHECKER_CYCLE=str((out / 'cycle.jsonl').resolve()))
                env['EP_CHECKER_KEEP_SPOOL'] = '1'
                if args.reuse_spool and spools:
                    env['EP_CHECKER_REUSE_SPOOL'] = str(spools[0].resolve())
                receipts, simouts, faults = [], [], []
                config_path = next(root.glob('order_manifest_tc*.json'))
                config = json.loads(config_path.read_text())
                tc = config['tc']
                launch = tmp / 'launch.txt'
                launch.write_text('[ORDER-LAUNCH] ' + ' '.join('%s=%s' % (k, v)
                    for k, v in config.items()) + '\n')
                faults.append(str(launch))
                sources = [root / ('simout_tc%d_node%d.log.zst' % (tc, n)) for n in range(config['nodes'])]
                sources += sorted(root.rglob('*.oev.zst'))
                decode_start = time.monotonic()
                for source in sources:
                    target = tmp / source.relative_to(root).with_suffix('')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    archive_receipt = json.loads(source.with_name(source.name + '.archive.json').read_text())
                    expected = archive_receipt['decoded_bytes'], archive_receipt['sha256']
                    if shutil.disk_usage(tmp).free < expected[0] + 32 * 2**30:
                        raise RuntimeError('insufficient real disk for decoded evidence + 32 GiB reserve')
                    if args.reuse_decoded and target.exists() and target.stat().st_size == expected[0]:
                        old = json.loads((out / 'decode.json').read_text())
                        assert any(r['source'] == str(source) and r['verified'] and
                            (r['decoded_bytes'], r['sha256']) == expected for r in old), 'missing decode receipt'
                        size, digest = expected
                    else:
                        with source.open('rb') as src, target.open('wb') as dst:
                            digest, size = transform(src, dst, decompress=True)
                    if (size, digest) != expected:
                        raise RuntimeError('archive SHA256/size mismatch: ' + str(source))
                    receipts.append(dict(source=str(source), decoded_bytes=size, sha256=digest, verified=True))
                    (simouts if source.name.startswith('simout_tc') else faults).append(str(target))
                    if not args.reuse_decoded:
                        (out / 'decode.json').write_text(json.dumps(receipts, indent=2))
                    print('DECODE ' + item + ' ' + str(source.relative_to(root)) + ' ' + str(size), flush=True)
                row['decompress_time_s'] = time.monotonic() - decode_start
                (out / 'decode.json').write_text(json.dumps(receipts, indent=2))
                row['archives_verified'] = len(receipts)
                row['decoded_bytes'] = sum(r['decoded_bytes'] for r in receipts)
                command = [sys.executable, 'tests/e2e/verify.py', '--tc', str(tc),
                           '--max-rss-mib', str(args.max_rss_mib), '--simout'] + simouts + ['--fault-log'] + faults
                (out / 'command.json').write_text(json.dumps(command, indent=2))
                start = time.monotonic()
                high = 0
                with (out / 'verify.log').open('w') as log:
                    child = subprocess.Popen(command, env=env, stdout=log, stderr=subprocess.STDOUT)
                    (out / 'checker-pid.json').write_text(json.dumps(dict(pid=child.pid)))
                    while child.poll() is None:
                        try:
                            for line in Path('/proc/%d/status' % child.pid).read_text().splitlines():
                                if line.startswith('VmHWM:'):
                                    high = max(high, int(line.split()[1]))
                        except FileNotFoundError:
                            pass
                        time.sleep(0.05)
                row['checker_time_s'] = round(time.monotonic() - start, 3)
                row['exit_code'] = child.returncode
                if (out / 'stats.json').exists():
                    stats = json.loads((out / 'stats.json').read_text())
                    high = max(high, stats.get('vm_hwm_kib', 0))
                row['peak_RSS_MiB'] = round(high / 1024, 3)
                text = (out / 'verify.log').read_text()
                row['message'] = text
                row['verdict'] = ('PASS' if child.returncode == 0 else 'FAIL'
                    if '>>> TC%d FAILED <<<' % tc in text and 'ERROR(tooling)' not in text else 'ERROR')
                row['data_complete_correct'] = row['verdict'] == 'PASS'
                if (out / 'reject.json').exists():
                    row['reject'] = json.loads((out / 'reject.json').read_text())
                row['closed_receipt'] = json.loads((root / 'result.json').read_text()).get('observation')
                if args.keep_decoded and tmp != retained:
                    if retained.exists():
                        shutil.rmtree(retained)
                    tmp.rename(retained)
        except Exception as error:
            row.update(verdict='ERROR', message=type(error).__name__ + ': ' + str(error), data_complete_correct=False)
        (out / 'result.json').write_text(json.dumps(row, indent=2))
        results.append(row)
        (args.output / 'results.json').write_text(json.dumps(results, indent=2))
        print(json.dumps(row), flush=True)
    return int(any(r['verdict'] == 'ERROR' for r in results))


if __name__ == '__main__':
    raise SystemExit(main())
