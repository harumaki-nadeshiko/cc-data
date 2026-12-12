from pathlib import Path
import json,shutil,hashlib
assert Path('/.dockerenv').exists()
b=Path('/campaign');out=b/'business-barrier-sealed-20261124';out.mkdir(exist_ok=False)
jobs=[b/'business-barrier-8n-off-20261124',b/'business-barrier-8n-off-v2-20261124']+sorted((b/'business-barrier-matrix-20261124').iterdir())
rows=[]
for j in jobs:
 r=next(j.glob('build/tigon/sim-*'));d=json.loads((r/'result.json').read_text());dst=out/j.name;dst.mkdir()
 for p in j.glob('*.txt'):shutil.copy2(p,dst/p.name)
 for p in r.rglob('*'):
  if p.is_file() and (p.suffix in ('.json','.jsonl') or p.name in ('guest.log','guest.err','release') or p.suffix=='.arrived'):
   q=dst/p.relative_to(r);q.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,q)
 rows.append(dict(label=j.name,status=d.get('status'),barrier=d.get('business_barrier_passed'),nodes=d.get('barrier_nodes'),
   wall=d['elapsed_seconds'],shutdown=d.get('post_barrier_node_shutdown'),failures=d.get('pre_barrier_failures'),sha256=d['sha256']))
(out/'summary.json').write_text(json.dumps(rows,indent=2))
h={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
(out/'sha256.json').write_text(json.dumps(h,indent=2));print(out)
print([{k:v for k,v in r.items() if k!='sha256'} for r in rows])
