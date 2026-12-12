#!/usr/bin/env python3
import gzip
import hashlib
import json
from pathlib import Path
import sys
assert Path('/.dockerenv').exists()
d=Path(sys.argv[1]);report={}
for n in range(2):
    p=d/f'node{n}/chi-window.gz'
    h=hashlib.sha256();count=0;selected=[]
    if not p.exists():continue
    try:
        for line in gzip.open(p,'rb'):
            h.update(line);count+=1
            if b'10002eb3280' in line or b'[0x10002eb3280' in line:selected.append(f'{count}: '+line.decode(errors='replace'))
    except EOFError:report['truncated'+str(n)]=True
    (d/f'node{n}-line-trace.txt').write_text(''.join(selected))
    report[n]=dict(raw_sha256=h.hexdigest(),gzip_sha256=hashlib.sha256(p.read_bytes()).hexdigest(),lines=count,selected=len(selected))
(d/'debug-manifest.json').write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
