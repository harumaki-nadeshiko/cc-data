#!/usr/bin/env python3
import collections
import json
from pathlib import Path
import re
import sys
assert Path('/.dockerenv').exists()
path = Path(sys.argv[1])
allocs, wrong, overlap = {}, [], []
for line in path.open(errors='replace'):
    if '[P5-FILL]' in line:
        m = re.search(r'owner=(\d+).*actual_pid=(\d+)', line)
        if m and m[1] != m[2]:
            wrong.append(line.strip())
    if '[P5-ALLOC]' in line:
        m = re.search(r'pid=(\d+).*va=([0-9a-f]+) pa=([0-9a-f]+) size=([0-9a-f]+)', line)
        pid, va, pa, size = int(m[1]), int(m[2],16), int(m[3],16), int(m[4],16)
        for off in range(0,size,4096):
            if pa+off in allocs and allocs[pa+off] != (pid,va+off):
                overlap.append(dict(previous=allocs[pa+off], current=(pid,va+off), pa=hex(pa+off)))
            allocs[pa+off] = (pid,va+off)
print(json.dumps(dict(wrong_fill=wrong[:10], wrong_fill_count=len(wrong),
                     reused_pa=overlap[:20], reused_pa_count=len(overlap),
                     pages_per_pid=dict(collections.Counter(pid for pid,va in allocs.values()))),indent=2))
