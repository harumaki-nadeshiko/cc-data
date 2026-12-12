from pathlib import Path
import json,hashlib,shutil,os
assert Path('/.dockerenv').exists()
b=Path('/campaign');out=b/os.environ.get('P6_SEAL_NAME','a-snapshot-sealed-20261124');out.mkdir(exist_ok=False)
summary=[]
for label in os.environ.get('P6_SEAL_CASES','reg32-s01,fault2-s01,fault2-s02').split(','):
 j=b/('a-snapshot-'+label);r=next(j.glob('build/tigon/sim-*'));d=out/label;d.mkdir()
 for p in r.rglob('*'):
  if p.is_file() and (p.suffix in ('.json','.jsonl','.arrived') or p.name in ('guest.log','guest.err','processes-before.txt','processes-after.txt','release')):
   q=d/p.relative_to(r);q.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,q)
 total=0
 for p in (r/'responsibility-snapshots').glob('*.jsonl'):
  rows=[json.loads(l) for l in p.read_text().splitlines()];total+=p.stat().st_size
  for row in rows:
   if 'truncated' in row:assert row['total']==row['emitted']+row['truncated']
 assert total<16*1024*1024
 v=json.loads((r/'result.json').read_text());summary.append(dict(label=label,status=v['status'],wall=v['elapsed_seconds'],snapshot_bytes=total,oom=v['oom_gate_passed']))
(out/'summary.json').write_text(json.dumps(summary,indent=2))
h={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
(out/'sha256.json').write_text(json.dumps(h,indent=2));print(out,len(h));print(summary)
