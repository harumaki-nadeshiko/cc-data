from pathlib import Path
import json,shutil,hashlib
assert Path('/.dockerenv').exists()
b=Path('/campaign');out=b/'a-prebarrier-diagnosis-sealed-20261124';out.mkdir(exist_ok=False)
jobs={'rerun':b/'a-ycsb-8n-diagnosis-20261124-r1',
 'a06-off':b/'p6-a06-matrix-20261123/jobs/a06m-8n1s-32off',
 'a06-on':b/'p6-a06-matrix-20261123/jobs/a06m-8n1s-32on'}
summary=[]
for label,j in jobs.items():
 r=next(j.glob('build/tigon/sim-*'));d=out/label;d.mkdir()
 for p in r.rglob('*'):
  if p.is_file() and (p.suffix in ('.json','.jsonl','.arrived') or p.name in ('guest.log','guest.err','release','processes-before.txt','processes-after.txt')):
   target=d/p.relative_to(r);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,target)
 receipt=json.loads((r/'result.json').read_text())
 summary.append(dict(label=label,run=r.name,passed=receipt['passed'],wall=receipt['elapsed_seconds'],
   status=receipt.get('status'),sha256={k:v for k,v in receipt['sha256'].items() if k.endswith(('elf','gem5.fast','ubio'))}))
(out/'summary.json').write_text(json.dumps(summary,indent=2))
h={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
(out/'sha256.json').write_text(json.dumps(h,indent=2));print(out,len(h))
