#!/usr/bin/env python3
"""Preserve small evidence plus full-trace checksums; do not relabel partial gates."""
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2];build=root/'build/mysql_dsm'
dest=root/'apps/mysql_dsm/evidence/chi-20261109';dest.mkdir(parents=True,exist_ok=True)
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1<<20),b''):h.update(block)
    return h.hexdigest()
manifest=dict(runs={},sources={})
for name in ('cp1','cp2','cp3','cp4','cv1','cm1','cm2','cm3','ch1','ch2'):
    source=build/name
    if not (source/'result.json').exists():continue
    with (source/'extract.log').open('w') as log:
        subprocess.run(['python3','apps/mysql_dsm/chi_evidence.py',str(source)],cwd=root,stdout=log,check=True)
    result=json.loads((source/'result.json').read_text())
    target=dest/name;target.mkdir(exist_ok=True)
    for pattern in ('*.json','*.summary.log','node*/*.log','node*/*.err','node*/architecture.json','run*/n*/server*.err'):
        for path in source.glob(pattern):
            rel=path.relative_to(source);(target/rel).parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(path,target/rel)
    manifest['runs'][name]=dict(result=result,full_traces={str(p.relative_to(root)):dict(sha256=sha(p),bytes=p.stat().st_size)
        for p in source.glob('*.log.gz')})
for name in ('chi-build.json','chi-gem5-build.json'):
    shutil.copy2(build/name,dest/name)
for path in (root/'apps/mysql_dsm').iterdir():
    if path.is_file():manifest['sources'][str(path.relative_to(root))]=sha(path)
(dest/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(dest)
