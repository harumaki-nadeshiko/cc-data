#!/usr/bin/env python3
"""Losslessly archive closed-run multi-GB stats; verify raw SHA before removal."""
import gzip
import hashlib
import json
from pathlib import Path
import sys

assert Path('/.dockerenv').exists(), 'Docker-only'
out=Path(sys.argv[1])
assert (out/'result.json').exists(), 'Only closed campaigns'
if (out/'terminal-audit.json').exists() and not (out/'final-stats-summary.json').exists():
    audit=json.loads((out/'terminal-audit.json').read_text())
    final={n:dict(tick=row['sim_tick'],cpu1=row['cpu1_insts'])
           for n,row in audit['nodes'].items()}
    assert all(row['tick'] is not None and row['cpu1'] is not None for row in final.values())
    (out/'final-stats-summary.json').write_text(json.dumps(final,indent=2)+'\n')
receipts={}
for source in out.glob('node*/stats.txt'):
    target=source.with_suffix('.txt.gz')
    assert not target.exists(), str(target)
    digest=hashlib.sha256()
    raw_bytes=0
    with source.open('rb') as src,gzip.open(target,'wb',compresslevel=1) as dst:
        for block in iter(lambda:src.read(1<<20),b''):
            digest.update(block);raw_bytes+=len(block);dst.write(block)
    recovered=hashlib.sha256()
    with gzip.open(target,'rb') as src:
        for block in iter(lambda:src.read(1<<20),b''):recovered.update(block)
    assert recovered.hexdigest()==digest.hexdigest()
    receipts[str(source)]=dict(raw_bytes=raw_bytes,raw_sha256=digest.hexdigest(),
                              archive=str(target),archive_bytes=target.stat().st_size,
                              verified_decompression=True)
    source.unlink()
(out/'stats-archive.json').write_text(json.dumps(receipts,indent=2)+'\n')
print(json.dumps(receipts,indent=2))
