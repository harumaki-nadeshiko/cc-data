"""Seal receipts (not simulation binaries/core images), Docker only."""
from pathlib import Path
import json
import shutil
import hashlib
import time
import os
assert Path('/.dockerenv').exists()
base=Path('/campaign')
out=base/('systematic-sealed-'+str(int(time.time())))
out.mkdir()
summary=[]
for name in os.environ.get('RU_SEAL_CAMPAIGNS',
    'systematic-a03-4way48g-20261122,systematic-a05-4way48g-20261122').split(','):
    campaign=base/name
    dest=out/name; dest.mkdir()
    for p in campaign.glob('*.json*'): shutil.copy2(p,dest/p.name)
    data=json.loads((campaign/'status.json').read_text())
    pressures=[json.loads(x) for x in (campaign/'pressure.jsonl').read_text().splitlines()]
    pressure=dict(min_available=min(x['available_bytes'] for x in pressures),
        max_some=max(x['psi']['some']['avg10'] for x in pressures),
        max_full=max(x['psi']['full']['avg10'] for x in pressures))
    for row in data['rows']:
        job=campaign/row['label']; target=dest/row['label']; target.mkdir()
        for p in job.glob('*.json'): shutil.copy2(p,target/p.name)
        for p in job.glob('manual-stall-*'): shutil.copy2(p,target/p.name)
        attribution=job/'attribution'
        if attribution.exists(): shutil.copytree(attribution,target/'attribution')
        run=next((job/'build/tigon').glob('sim-*'))
        rt=target/run.name; rt.mkdir()
        for p in run.rglob('*'):
            if not p.is_file(): continue
            if p.suffix in ('.json','.jsonl') or p.name in ('guest.log','guest.err','commands.txt','environment.txt'):
                dst=rt/p.relative_to(run); dst.parent.mkdir(parents=True,exist_ok=True); shutil.copy2(p,dst)
        for p in (job/'captures').glob('*/*'):
            if p.is_file() and p.suffix in ('.txt','.json','.jsonl'):
                dst=target/p.relative_to(job);dst.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,dst)
        samples=attribution/'memory.jsonl'
        # Keep the exact peak source in the receipt; do not substitute exited RSS.
        manual=job/'manual-stall-receipt.json'
        if manual.exists():
            prior=json.loads(manual.read_text()); status='MANUAL_STOP_NON_OOM_STALL'
            wall=prior['stop_wall']-prior['started']
        else: status=row['status'];wall=row['wall']
        summary.append(dict(campaign=name,label=row['label'],status=status,wall=wall,
            commits=row.get('commits'),sampled_peak_bytes=row.get('memory_peak_bytes'),
            sha256=row['sha256'],host_pressure=pressure,checks=row.get('checks')))
(out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
hashes={}
for p in out.rglob('*'):
    if p.is_file(): hashes[str(p.relative_to(out))]=hashlib.sha256(p.read_bytes()).hexdigest()
(out/'sha256.json').write_text(json.dumps(hashes,indent=2)+'\n')
print(out)
print(json.dumps(summary,indent=2))
