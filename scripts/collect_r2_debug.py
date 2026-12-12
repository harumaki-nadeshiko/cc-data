#!/usr/bin/env python3
"""Run exactly the 33 attributed failures, inside Docker on the collection host."""
import json
import sys
from pathlib import Path
import run_se_atomic_matrix as matrix


def main():
    if not Path('/.dockerenv').exists():
        raise SystemExit('Docker ubcc-dev:ubuntu20.04 required')
    output = Path(sys.argv[1]).resolve()
    if output.exists() and any(output.iterdir()):
        raise SystemExit('collection output must be new/empty')
    args = matrix.parser().parse_args(['--rounds', '50', '--seeds', '101'])
    items = []
    for item in matrix.expand(args):
        group, arm, entry = item['group'], item['arm'], item['entry']
        take = (group == 'E' or
                (group == 'F' and (entry == 'llsc' or (item['tc'] == 250 and arm == 'ha-vi'))) or
                (group == 'G') or
                (group == 'H' and entry == 'llsc' and arm in ('vanilla', 'optimized')))
        if take:
            items.append(item)
    assert len(items) == 33
    selection = output.parent / (output.name + '-items.json')
    selection.write_text(json.dumps(items, indent=2) + '\n')
    # main owns manifests, admission accounting, immutable SHA checks and raw logs.
    sys.argv = ['run_se_atomic_matrix.py', '--items-file', str(selection), '--rounds', '50',
                '--seeds', '101', '--jobs', '12', '--slots', '180', '--ram-gib', '256',
                '--timeout', '900', '--run-prefix', 'r2-debug', '--output', str(output)]
    return matrix.main()


if __name__ == '__main__':
    sys.exit(main())
