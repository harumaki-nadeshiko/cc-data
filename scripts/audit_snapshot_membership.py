#!/usr/bin/env python3
"""Docker-only exhaustive physical chunk/EOF audit, independent of verdict."""
import argparse
import collections
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests/e2e'))
from fence_evidence import Snapshots
from memory_order_verify import fields


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('files', type=Path, nargs='+')
    args = p.parse_args()
    assert Path('/.dockerenv').exists(), 'Docker required'
    results = []
    for path in args.files:
        counts = collections.Counter()
        errors, assembler = [], Snapshots()
        with path.open() as stream:
            for lineno, line in enumerate(stream, 1):
                if '[ORDER-FENCE]' not in line:
                    continue
                e = fields(line)
                if 'fenceId' not in e or 'phase' not in e:
                    continue
                counts[e['phase']] += 1
                if e['phase'] in ('SNAPSHOT', 'SNAPSHOT-ACCESS') and 'chunks' in e:
                    members = [] if e['accesses'] == 'none' else e['accesses'].split(',')
                    if len(members) != int(e['accessCount']) or len(members) > 256:
                        counts['invalid_membership'] += 1
                        if len(errors) < 5:
                            errors.append(dict(line=lineno, phase=e['phase'], fenceId=e['fenceId'],
                                generation=e['contextGeneration'], chunkIndex=e['chunkIndex'],
                                declared=int(e['accessCount']), actual=len(members), line_bytes=len(line)))
                try:
                    assembler.consume(e)
                except (KeyError, ValueError) as error:
                    counts['assembly_error'] += 1
                    if len(errors) < 5:
                        errors.append(dict(line=lineno, message=str(error)))
                    assembler = Snapshots()
        results.append(dict(path=str(path), counts=dict(counts), examples=errors,
                            eof_pending_snapshots=len(assembler.pending)))
    args.output.write_text(json.dumps(results, indent=2))
    print(json.dumps(results), flush=True)


if __name__ == '__main__':
    main()
