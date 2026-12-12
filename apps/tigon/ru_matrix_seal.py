"""Seal selected terminal receipts for the candidate09 matrix, preserving failures."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil

assert Path('/.dockerenv').exists(), 'Docker required'
p=argparse.ArgumentParser();p.add_argument('root',type=Path);a=p.parse_args()
d=json.loads((a.root/'matrix-summary.json').read_text());runs={r['run']:r for r in d['runs']}
assert len(d['cells'])==10 and all(c['status'] in ('PASS','FAIL') for c in d['cells'])
out=a.root/'matrix09-sealed';out.mkdir(exist_ok=False)
for c in d['cells']:
    r=runs[c['run']];source=a.root/c['run'];dest=out/c['label'];dest.mkdir()
    (dest/'audit.json').write_text(json.dumps(r,indent=2)+'\n')
    for path in source.rglob('*'):
        if not path.is_file() or 'ipc' in path.relative_to(source).parts or 'order' in path.relative_to(source).parts:continue
        if path.suffix not in ('.json','.jsonl','.log','.err','.txt'):continue
        target=dest/path.relative_to(source);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(path,target)
    assert json.loads((dest/'result.json').read_text())['passed']==(c['status']=='PASS')
for name in ('matrix-summary.json','matrix-complete.json','matrix-results.md'):
    shutil.copy2(a.root/name,out/name)
for path in a.root.glob('audit-*.txt'):shutil.copy2(path,out/path.name)
manifest={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
(out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print('sealed',len(d['cells']),'cells',sum(c['status']=='PASS' for c in d['cells']),'PASS',sum(c['status']=='FAIL' for c in d['cells']),'FAIL',out)
