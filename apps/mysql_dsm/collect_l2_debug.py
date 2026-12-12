#!/usr/bin/env python3
import gzip
import hashlib
import json
from pathlib import Path
import shutil
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2];build=root/'build/mysql_dsm';source=build/'dm2'
dest=root/'apps/mysql_dsm/evidence/l2-debug-20261110';dest.mkdir(parents=True,exist_ok=True)
manifest={}
for name in ('result.json','commands.json','environment.json','debug-manifest.json','gdb-key-snapshots.json',
             'gdb-snapshot.txt','node1-line-trace.txt','resources.jsonl','gem51.summary.log'):
    p=source/name
    if name.endswith('.txt') or name.endswith('.jsonl'):
        with p.open('rb') as src,gzip.open(dest/(name+'.gz'),'wb') as dst:shutil.copyfileobj(src,dst)
    else:shutil.copy2(p,dest/name)
for n in range(2):
    target=dest/f'node{n}';target.mkdir(exist_ok=True)
    for name in ('chi-window.gz','architecture.json','config.ini'):
        p=source/f'node{n}'/name
        shutil.copy2(p,target/name)
for name in ('chi-debug-build.log','chi-debug-ndebug-build.log','chi-debug-resume-build.log','chi-debug-flags.txt'):
    p=build/name
    with p.open('rb') as src,gzip.open(dest/(name+'.gz'),'wb') as dst:shutil.copyfileobj(src,dst)
for path in dest.rglob('*'):
    if path.is_file() and path.name!='manifest.json':manifest[str(path.relative_to(dest))]=hashlib.sha256(path.read_bytes()).hexdigest()
(dest/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(dest)
