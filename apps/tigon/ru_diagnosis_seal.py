"""Collect diagnosis results without replacing the original failure receipt."""
from pathlib import Path
import hashlib
import json
import shutil
assert Path('/.dockerenv').exists()
root=Path('/campaign');out=root/'diagnosis09-evidence-v1';out.mkdir(exist_ok=False)
rows=[]
for job in sorted((root/'jobs').glob('diagnose09-*')):
    for run in (job/'build/tigon').glob('sim-*'):
        f=run/'result.json'
        if not f.exists():continue
        d=json.loads(f.read_text());nodes={}
        for g in run.glob('node*/guest.log'):
            nodes[g.parent.name]=g.read_text()[-1500:]
        rows.append(dict(job=job.name,run=str(run.relative_to(root)),passed=d['passed'],wall=d['elapsed_seconds'],exits=d['exits_before_cleanup'],sha256=d['sha256'],node_tails=nodes))
        dest=out/job.name/run.name;dest.mkdir(parents=True)
        for pattern in ('result.json','environment.json','launches.jsonl','node*/guest.log','node*/drain.json'):
            for p in run.glob(pattern):
                target=dest/p.relative_to(run);target.parent.mkdir(exist_ok=True,parents=True);shutil.copy2(p,target)
    for pattern in ('diagnostic-*.json','diagnostic-*.patch','hardlink-repair.json','ru-snapshot*.txt','ru-snapshot*.state.txt'):
        for p in job.glob(pattern):
            target=out/job.name/p.name;target.parent.mkdir(exist_ok=True,parents=True);shutil.copy2(p,target)
for p in root.glob('compare-*-42g.txt'):shutil.copy2(p,out/p.name)
for p in root.glob('audit-diag-v3-*.txt'):shutil.copy2(p,out/p.name)
(out/'results.json').write_text(json.dumps(rows,indent=2)+'\n')
manifest={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
(out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
for r in rows:print(r['job'],r['passed'],r['wall'],r['run'])
