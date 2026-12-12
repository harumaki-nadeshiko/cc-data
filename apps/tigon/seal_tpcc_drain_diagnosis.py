from pathlib import Path
import shutil,json,hashlib
assert Path('/.dockerenv').exists()
b=Path('/campaign');out=b/'tpcc-drain-diagnosis-sealed-20261124';out.mkdir(exist_ok=False)
for label,job in [('diagnostic',b/'tpcc-drain-diagnostic-20261124'),
 ('original-off',b/'p6-a06-tpcc-matrix-20261124/jobs/a06t-8n1s-32off'),
 ('original-on',b/'p6-a06-tpcc-matrix-20261124/jobs/a06t-8n1s-32on')]:
 dst=out/label;dst.mkdir();r=next(job.glob('build/tigon/sim-*'))
 for p in job.glob('*.txt'):shutil.copy2(p,dst/p.name)
 for p in job.glob('*.log'):shutil.copy2(p,dst/p.name)
 for p in r.rglob('*'):
  if p.is_file() and (p.suffix in ('.json','.jsonl') or p.name in ('guest.log','guest.err')):
   q=dst/r.name/p.relative_to(r);q.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,q)
 targets=[]
 for p in r.glob('*.log'):
  for n,line in enumerate(p.open(errors='replace'),1):
   if any(s in line for s in ('100214c0','216172782113784493','504403158265496932',
       'RU-RECOVERY','POST-EXIT','TERMINATE','PEER-EXIT','DRAIN','NODE-FINAL')):
    targets.append(f'{p.name}:{n}: {line}')
 (dst/'timeline.txt').write_text(''.join(targets))
hashes={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
(out/'sha256.json').write_text(json.dumps(hashes,indent=2));print(out,len(hashes))
