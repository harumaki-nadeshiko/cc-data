#!/usr/bin/env python3
"""Archive the P5 L2 dispatch fix, A/B evidence and partial full-stack runs."""
import gzip
import hashlib
import json
from pathlib import Path
import shutil
assert Path('/.dockerenv').exists()
root = Path(__file__).resolve().parents[2]
build = root / 'build/mysql_dsm'
dest = root / 'apps/mysql_dsm/evidence/l2-fix-20261111'
dest.mkdir(parents=True, exist_ok=True)
manifest = {'binary_sha256': {
    'gem5_fixed_opt': hashlib.sha256((build/'se-work/gem5/build/ARM/gem5.opt').read_bytes()).hexdigest(),
    'mysql_dsm_chi_arm': hashlib.sha256((build/'mysql_dsm.chi.arm').read_bytes()).hexdigest(),
    'mysqld': hashlib.sha256((root/'apps/phase3/transparent/mysql-rootfs/usr/sbin/mysqld').read_bytes()).hexdigest(),
}, 'runs': {}}
for name in ('dm2','fix1','tt4','fp0','tp1','sp1','sp2_200000','sp3_100000','sp4_150000','spc'):
    source = build / name
    if not (source/'result.json').exists():
        continue
    target = dest/name
    target.mkdir(exist_ok=True)
    for file in ('result.json','commands.json','environment.json','architecture.json','progress.json','debug-manifest.json','gdb-key-snapshots.json'):
        p = source/file
        if p.exists():
            if file.endswith('.json') and file in ('gdb-key-snapshots.json',):
                with p.open('rb') as src, gzip.open(target/(file+'.gz'),'wb') as dst:
                    shutil.copyfileobj(src,dst)
            else:
                shutil.copy2(p,target/file)
    for n in range(2):
        for file in (f'gem5{n}.summary.log', f'node{n}/architecture.json'):
            p = source/file
            if p.exists():
                q = target/file
                q.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p,q)
    summary = json.loads((source/'result.json').read_text())
    manifest['runs'][name] = dict(passed=summary.get('passed'), error=summary.get('error'),
        wall=summary.get('wall_seconds'), evidence=summary.get('evidence'),
        cpu=summary.get('cpu', 'o3'), exits=summary.get('exits'),
        full_logs={str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in source.glob('*.log.gz')})
for file in ('l2-hazard-dispatch.patch','chi-fix-build.log'):
    p = build/file
    if p.exists():
        if file.endswith('.log'):
            with p.open('rb') as src, gzip.open(dest/(file+'.gz'),'wb') as dst:
                shutil.copyfileobj(src,dst)
        else:
            shutil.copy2(p,dest/file)
for path in dest.rglob('*'):
    if path.is_file() and path.name != 'manifest.json':
        manifest.setdefault('evidence_sha256', {})[str(path.relative_to(dest))] = hashlib.sha256(path.read_bytes()).hexdigest()
(dest/'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
print(dest)
