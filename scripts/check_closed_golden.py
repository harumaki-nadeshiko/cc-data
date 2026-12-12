#!/usr/bin/env python3
"""Docker-only strict recheck of the original golden 36 closed evidence sets."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from zstd_archive import transform


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--golden', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--results', type=Path, help='recheck tooling-only records from this full result set')
    p.add_argument('--item-id', help='one exact item, for bounded parallel replay admission')
    args = p.parse_args()
    assert Path('/.dockerenv').exists()
    args.output.mkdir(parents=True, exist_ok=True)
    rows = json.loads((args.results or args.golden / 'logs/acceptance/results.json').read_text())
    results = []
    for i, row in enumerate(rows):
        if args.item_id and row['item_id'] != args.item_id:
            continue
        if args.results and row['status'] != 'ERROR' and not str(row.get('watchdog_status', '')).startswith('FAIL_OBSERVATION_BACKLOG'):
            continue
        if row['tc'] not in (254, 260, 261, 262, 263, 264, 256, 257, 258, 259):
            continue
        # acceptance retains the run_id/log_base of its actual strict receipt.
        root = args.golden / row['log_base'].removeprefix('/work/') if hasattr(str, 'removeprefix') else args.golden / row['log_base'][len('/work/'):]
        with tempfile.TemporaryDirectory(prefix='golden-') as tmp:
            tmp = Path(tmp)
            simouts, faults = [], []
            for node in range(row['nodes']):
                source = root / ('simout_tc%d_node%d.log' % (row['tc'], node))
                target = tmp / source.name
                if source.exists():
                    target = source
                elif source.with_suffix(source.suffix + '.zst').exists():
                    with source.with_suffix(source.suffix + '.zst').open('rb') as src, target.open('wb') as dst:
                        transform(src, dst, decompress=True)
                else:
                    source = args.golden / 'build/runs' / row['run_id'] / ('tc%d/m5out/node%d/simout_n%d' % (row['tc'], node, node))
                    if source.exists():
                        target = source
                    elif source.with_name(source.name + '.zst').exists():
                        with source.with_name(source.name + '.zst').open('rb') as src, target.open('wb') as dst:
                            transform(src, dst, decompress=True)
                    else:
                        raise FileNotFoundError(source)
                simouts.append(str(target))
            faults = list(map(str, root.glob('*.oev.gz')))
            faults += list(map(str, root.glob('*tc%d_*/*.oev.gz' % row['tc'])))
            launch = root / ('order_manifest_tc%d.json' % row['tc'])
            if launch.exists():
                # Match run_multi's authoritative launch input; TC264's complete
                # single-model configuration is not repeated in every guest line.
                target = tmp / 'launch.txt'
                config = json.loads(launch.read_text())
                target.write_text('[ORDER-LAUNCH] ' + ' '.join('%s=%s' % (k, v) for k, v in config.items()) + '\n')
                faults.insert(0, str(target))
            out = args.output / ('%02d' % i)
            out.mkdir(exist_ok=True)
            env = dict(os.environ, EP_CHECKER_STATS=str(out / 'stats.json'),
                EP_CHECKER_CYCLE=str(out / 'cycle.jsonl'), EP_CHECKER_PROGRESS=str(out / 'progress.json'),
                EP_ORDER_EVIDENCE_ROOT=str(out), SQLITE_TMPDIR=str(out))
            start = time.monotonic()
            with (out / 'verify.log').open('w') as log:
                code = subprocess.run([sys.executable, 'tests/e2e/verify.py', '--tc', str(row['tc']),
                    '--simout'] + simouts + ['--fault-log'] + faults, env=env, stdout=log, stderr=subprocess.STDOUT).returncode
            verdict = (out / 'verify.log').read_text()
            determinate_failure = '>>> TC%d FAILED <<<' % row['tc'] in verdict and 'ERROR(tooling)' not in verdict
            result = dict(item_id=row['item_id'], old_status=row['status'], status='PASS' if code == 0 else 'FAIL' if determinate_failure else 'ERROR',
                elapsed_sec=time.monotonic() - start, log=str(out / 'verify.log'))
            result['verifier_only'] = True
            result['stats'] = json.loads((out / 'stats.json').read_text()) if (out / 'stats.json').exists() else {}
            results.append(result)
            (args.output / 'results.json').write_text(json.dumps(results, indent=2))
            print(json.dumps(result), flush=True)
            if code and not args.results:
                return code
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
