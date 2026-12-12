#!/usr/bin/env python3
"""Archive the owner-fix diagnosis and final two-node result without replacing 1n evidence."""
import gzip
import hashlib
import json
from pathlib import Path
import shutil
assert Path('/.dockerenv').exists()
root = Path(__file__).resolve().parents[2]
build = root/'build/mysql_dsm'
dest = root/'apps/mysql_dsm/evidence/loader-fix-20261109'
dest.mkdir(parents=True, exist_ok=True)
for name in ('loader-original','loader-diag','loader-fixed','loader-clean-fixed',
             'loader-analysis','page-owner'):
    source = build/name
    for path in source.rglob('*'):
        if not path.is_file() or path.suffix not in ('.json','.txt','.log','.err','.ini'):
            continue
        target = dest/name/path.relative_to(source)
        target.parent.mkdir(parents=True,exist_ok=True)
        if path.name == 'sim.log':
            with path.open('rb') as src, gzip.open(str(target)+'.gz','wb') as dst:
                shutil.copyfileobj(src,dst)
        else:
            shutil.copy2(path,target)
for name in ('loader-calls.log','loader-free-proof.log','loader-no-device.log'):
    with (build/name).open('rb') as src, gzip.open(dest/(name+'.gz'),'wb') as dst:
        shutil.copyfileobj(src,dst)
for name in ('se-fixed-build.json','se-fixed-build.log'):
    shutil.copy2(build/name,dest/name)
result = json.loads((build/'se-2n-8g/result.json').read_text())
assert result['passed'], 'Cannot archive a successful result before verification'
source = build/'se-2n-8g'
for path in source.rglob('*'):
    if not path.is_file() or 'data' in path.relative_to(source).parts:
        continue
    if path.suffix not in ('.json','.tsv','.sql','.log','.err','.ini','.txt','.py','.hh','.cc'):
        continue
    target = dest/'se-2n-8g'/path.relative_to(source)
    target.parent.mkdir(parents=True,exist_ok=True)
    if path.name == 'sim.log':
        with path.open('rb') as src,gzip.open(str(target)+'.gz','wb') as dst:
            shutil.copyfileobj(src,dst)
    else:
        shutil.copy2(path,target)
for name in ('se-2n-fixed1','se-2n-final'):
    target=dest/name;target.mkdir(exist_ok=True)
    shutil.copy2(build/name/'result.json',target/'result.json')
    with (build/name/'prepare/sim.log').open('rb') as src,gzip.open(target/'sim.log.gz','wb') as dst:
        shutil.copyfileobj(src,dst)
manifest = {'final_passed':True, 'files_sha256':{
    str(p.relative_to(dest)):hashlib.sha256(p.read_bytes()).hexdigest()
    for p in dest.rglob('*') if p.is_file() and p.name != 'manifest.json'}}
(dest/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(dest)
