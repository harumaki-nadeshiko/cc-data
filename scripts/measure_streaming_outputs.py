#!/usr/bin/env python3
"""Docker-only measurements of closed archives; never materialize decoded files."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

from check_closed_serial import ITEMS


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--runs', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--max-rss-mib', type=int, default=768)
    p.add_argument('--item', choices=ITEMS, action='append')
    args = p.parse_args()
    assert Path('/.dockerenv').exists(), 'Docker required'
    args.output.mkdir(parents=True, exist_ok=True)
    previous = args.output / 'results.json'
    rows = json.loads(previous.read_text()) if previous.exists() else []
    for item in args.item or ITEMS:
        root, out = args.runs / item, args.output / item
        out.mkdir(parents=True, exist_ok=True)
        manifest = next(root.glob('order_manifest_tc*.json'))
        config = json.loads(manifest.read_text())
        tc = config['tc']
        paths = [root / ('simout_tc%d_node%d.log.zst' % (tc, n)) for n in range(config['nodes'])]
        paths += sorted(root.rglob('*.oev.zst'))
        command = [sys.executable, 'scripts/check_streaming_order.py', '--tc', str(tc),
                   '--output', str(out), '--manifest', str(manifest), '--launch',
                   '--max-rss-mib', str(args.max_rss_mib)] + list(map(str, paths))
        print('START ' + item, flush=True)
        with (out / 'verify.log').open('w') as log:
            proc = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
        stats_path = out / 'stats.json'
        stats = json.loads(stats_path.read_text()) if stats_path.exists() else dict(
            verdict='ERROR(tooling)', message=(out / 'verify.log').read_text())
        prior = json.loads((root / 'result.json').read_text())
        stats.update(item=item, tc=tc, item_id=prior['item_id'], exit_code=proc.returncode)
        stats['closed_observation'] = prior.get('observation')
        stats['source_child_exit_codes'] = prior.get('child_exit_codes')
        (out / 'result.json').write_text(json.dumps(stats, indent=2))
        rows = [r for r in rows if r['item'] != item] + [stats]
        (args.output / 'results.json').write_text(json.dumps(rows, indent=2))
        print(json.dumps({k: v for k, v in stats.items() if k not in ('closed_observation', 'source_child_exit_codes')}), flush=True)
    return int(any(r['verdict'] == 'ERROR(tooling)' for r in rows))


if __name__ == '__main__':
    raise SystemExit(main())
