#!/usr/bin/env python3
"""Docker-only node5 diagnosis: preserve original verdict and unresolved identities."""
import argparse
import json
from pathlib import Path
import re

import phase4_baseline as p4


def main():
    assert Path('/.dockerenv').exists(), 'Docker required'
    p = argparse.ArgumentParser(__doc__)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--original', type=Path, required=True)
    a = p.parse_args()
    original = json.loads((a.original / 'result.json').read_text())
    runs = []
    for label in ('tx4', 'tx8', 'identity-tx2'):
        run = a.root / label / '8n1s-optimized-s901'
        r = json.loads((run / 'result.json').read_text())
        diag = run / 'diagnostic-60s.jsonl'
        runs.append(dict(label=label, status=r['status'], passed=r['passed'],
            wall_seconds=r['wall_seconds'], counts=r['counts'], errors=r['errors'],
            sim_seconds={n:d['sim_seconds'] for n,d in r['per_node'].items()},
            per_node={n:dict(counts={k:d[k] for k in ('requests','returns','committed')},
                failed_checks=[k for k,v in d['checks'].items() if not v],
                responsibilities=d['protocol_responsibilities'], drain=d['drain'],
                wal_bytes=d['wal_bytes'], ring=d['ring']) for n,d in r['per_node'].items()},
            exits=r['exits_before_cleanup'], artifacts=r['artifacts'],
            result_sha256=p4.sha(run/'result.json'),
            snapshots=len(diag.read_text().splitlines()) if diag.exists() else 0))
    run = a.root/'identity-tx2/8n1s-optimized-s901'
    wire, breakdown = {}, []
    for path in sorted(run.glob('*.log')):
        text = path.read_text().split('P4 TERMINAL TAIL',1)[0]
        for line in text.splitlines():
            if '[P4-NODE5-BREAKDOWN]' in line or '[P4-NODE5-PENDING]' in line:
                breakdown.append(dict(file=path.name,line=line))
            if '[P4-NODE5-WIRE]' in line:
                identity = re.search(r'reqId=(\d+)',line)
                if identity:
                    wire.setdefault(identity[1],[]).append(dict(file=path.name,line=line))
    processes = []
    for path in Path('/proc').iterdir():
        if not path.name.isdigit(): continue
        try:
            argv=(path/'cmdline').read_bytes().split(b'\0')
            if Path(argv[0].decode()).name in ('gem5-validate.fast','ubio','networksim'):
                processes.append(dict(pid=int(path.name),argv=[x.decode(errors='replace') for x in argv if x]))
        except (OSError,ValueError): pass
    result=dict(original=dict(path=str(a.original), status=original['status'],
        sha256=p4.sha(a.original/'result.json'), node5=original['per_node']['5']),
        runs=runs, diagnostic_breakdown=breakdown, diagnostic_wire_by_reqId=wire,
        original_failure_reqId=None,
        conclusion='tail/quiescence-sensitive; exact original pending identity and late/drop not proven because instrumented 2tx did not reproduce',
        active_simulator_children=processes)
    p4.save(a.root/'node5-analysis.json',result)
    for r in runs:
        print(json.dumps(dict(label=r['label'],status=r['status'],wall=r['wall_seconds'],counts=r['counts'],
            failed={n:d['failed_checks'] for n,d in r['per_node'].items()},sim_seconds=r['sim_seconds'])))
    print('diagnostic_reqIds',list(wire),'original_failure_reqId',None,'active_children',processes)


if __name__ == '__main__': main()
