from pathlib import Path
import hashlib,json,shutil
assert Path('/.dockerenv').exists()
b=Path('/campaign');out=b/'a-p0-final-sealed-20261124';out.mkdir(exist_ok=False)
for label in ('old-fault','new-fault','new-reg32'):
 j=b/f'a-p0-final-{label}-20261124';r=next(j.glob('build/tigon/sim-*'));d=out/label;d.mkdir()
 for p in r.rglob('*'):
  if p.is_file() and (p.suffix in ('.json','.jsonl','.arrived') or p.name in ('guest.log','guest.err','release','processes-before.txt','processes-after.txt')):
   q=d/p.relative_to(r);q.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,q)
 for name in ('run_sim.py','business_acceptance.py','sim_config.py'):
  shutil.copy2(j/'apps/tigon'/name,d/name)
 f=j/'post-barrier-fault.jsonl'
 if f.exists():shutil.copy2(f,d/f.name)
h={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
(out/'sha256.json').write_text(json.dumps(h,indent=2));print(out,len(h))
