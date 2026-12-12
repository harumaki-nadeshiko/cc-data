#!/usr/bin/env python3
"""Read-only shutdown timeline, including interrupted gzip streams. Not a verifier."""
import gzip
import json
from pathlib import Path
import re
import sys


def timeline(node):
    arch = json.loads((node / 'architecture.json').read_text())
    n = arch['node']
    client = arch['contexts'] - 1  # chi_config assigns the last context to the client
    guest = (node / 'p5.log').read_text()
    marker = re.search(r'P5-(?:CHI COMPLETE node=\d+|SHUTDOWN query-return) ns=(\d+)', guest)
    if not marker:
        return dict(node=n, query_return_seen=False)
    # P3 clock_gettime uses epoch 1e9 seconds, simulator ticks are ps.
    start = (int(marker[1]) - 10**18) * 1000
    error = node.parent / f'run{n}/n{n}/server-{arch["mode"]}.err'
    halts, io, exits = [], [], []
    truncated = False
    try:
        with gzip.open(node.parent / f'gem5{n}.log.gz', 'rt', errors='replace') as stream:
            for line in stream:
                if '[LLSC-LIFECYCLE] event=halt ' in line:
                    context, tick = map(int, re.search(r'context=(\d+) .*tick=(\d+)', line).groups())
                    if tick >= start:
                        halts.append((context, tick))
                elif '[P3-DEVICE]' in line:
                    match = re.search(r'op=(\w+) .*complete=(\d+) .*bytes=(\d+) result=(-?\d+)', line)
                    if match and int(match[2]) >= start:
                        io.append((match[1], int(match[2]), int(match[3]), int(match[4])))
                elif 'P5-CHI EXIT' in line or 'P5-CHI DRAIN' in line:
                    exits.append(line.strip())
    except EOFError:
        truncated = True
    return dict(node=n, query_return_ps=start, truncated=truncated,
                client_halt_delta_ns=[(t-start)/1000 for c,t in halts if c == client],
                server_halts_ps=[(c,t) for c,t in halts if c != client],
                post_query_io=len(io), last_io=io[-1:] or None,
                writes_16k=sum(op=='pwrite64' and size==rc==16384 for op,_,size,rc in io),
                fsync_ok=sum(op=='fsync' and rc==0 for op,_,_,rc in io),
                shutdown=[s for s in error.read_text().splitlines() if 'shutdown' in s.lower()],
                exits=exits)


if __name__ == '__main__':
    if not Path('/.dockerenv').exists():
        raise SystemExit('Docker only')
    print(json.dumps([timeline(node) for node in sorted(Path(sys.argv[1]).glob('node[0-9]*'))]))
