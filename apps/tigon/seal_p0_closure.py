from pathlib import Path
import json,shutil,hashlib
assert Path('/.dockerenv').exists()
b=Path('/campaign');out=b/'a-p0-closure-sealed-20261124';out.mkdir(exist_ok=False)
for name in ('regression32','fault2'):
 j=b/f'a-p0-closure-{name}-20261124';r=next(j.glob('build/tigon/sim-*'));d=out/name;d.mkdir()
 for p in r.rglob('*'):
  if p.is_file() and (p.suffix in ('.json','.jsonl','.arrived') or p.name in ('guest.log','guest.err','release','processes-before.txt','processes-after.txt')):
   q=d/p.relative_to(r);q.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,q)
 f=j/'post-barrier-fault.jsonl'
 if f.exists():shutil.copy2(f,d/f.name)
h={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
(out/'sha256.json').write_text(json.dumps(h,indent=2));print(out,len(h))
