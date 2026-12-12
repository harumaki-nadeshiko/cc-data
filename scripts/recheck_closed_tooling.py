#!/usr/bin/env python3
"""Docker-only corrected launch-aware replay of TC264/retired-dir tooling cases."""
import concurrent.futures
import json
from pathlib import Path
import subprocess
import sys


def main():
    assert Path('/.dockerenv').exists()
    root = Path('/work')
    source = root / 'logs/full-continuation/full609/results.json'
    rows = json.loads(source.read_text())
    selected = [r for r in rows if r['status'] == 'ERROR' and r['tc'] in (257, 264)]
    output = root / 'logs/disk-backed-recheck'
    output.mkdir(exist_ok=True)
    def run(pair):
        i, r = pair
        folder = output / str(i)
        code = subprocess.run([sys.executable, 'scripts/check_closed_golden.py',
            '--golden', str(root), '--results', str(source), '--output', str(folder),
            '--item-id', r['item_id']]).returncode
        if code:
            raise RuntimeError('replay driver failed: ' + r['item_id'])
        return json.loads((folder / 'results.json').read_text())[0]
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        for row in pool.map(run, enumerate(selected)):
            results.append(row)
            (output / 'results.json').write_text(json.dumps(results, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
