"""Seal until-first-failure receipts, separating observer/stop contamination."""
from pathlib import Path
import hashlib
import json
import re
import shutil
import subprocess

assert Path('/.dockerenv').exists()
root=Path('/campaign');base=root/'until-fail09';rows=[]
for job in sorted(base.glob('uf09-b*-r*-64off')):
    row=json.loads((job/'campaign-launch.json').read_text());run=next((job/'build/tigon').glob('sim-*'))
    result=run/'result.json';receipt=json.loads(result.read_text()) if result.exists() else None
    commits={};phases={}
    for p in run.glob('node*/guest.log'):
        t=p.read_text();c=re.findall(r'P6 TXN .*committed=(\d+)',t);ph=re.findall(r'P6 PHASE.*phase=(\w+)',t)
        commits[p.parent.name]=int(c[-1]) if c else 0;phases[p.parent.name]=ph[-1] if ph else None
    row.update(commits=commits,phase=phases,run=str(run.relative_to(root)),result=str(result.relative_to(root)) if receipt else None,
        wall=receipt['elapsed_seconds'] if receipt else None,exits=receipt['exits_before_cleanup'] if receipt else None,
        drain=receipt['drain_metrics'] if receipt else None,
        classification='FIRST_FAIL_SIGILL_OBSERVER_CONTAMINATED' if row['index']==1 else 'STOPPED_OR_SIGNAL_EXIT_AFTER_FIRST_FAIL',
        captures=[str(p.relative_to(root)) for p in sorted(job.glob('captures/*'))])
    rows.append(row)
summary=dict(outcome='FIRST_BATCH_STOPPED_AFTER_FIRST_FAIL',passes=0,first_fail=rows[0],rows=rows,
    limitation='GDB snapshots interfered with simulation scheduling and signal exits; no proven candidate-only root cause; no second batch')
(base/'complete.json').write_text(json.dumps(summary,indent=2)+'\n');(base/'status.json').write_text(json.dumps(summary,indent=2)+'\n')
sealed=root/'until-fail09-sealed';sealed.mkdir(exist_ok=False)
for name in ('complete.json','first-fail.json','stop-plan.json','status.json','progress.jsonl'):
    p=base/name
    if p.exists():shutil.copy2(p,sealed/name)
for row in rows:
    job=base/row['label'];dest=sealed/row['label'];dest.mkdir()
    (dest/'summary.json').write_text(json.dumps(row,indent=2)+'\n')
    run=root/row['run']
    for pattern in ('result.json','environment.json','launches.jsonl','*-pc.jsonl','*-live.json','node*/guest.log','node*/guest.err','node*/drain.json'):
        for p in run.glob(pattern):
            target=dest/'run'/p.relative_to(run);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,target)
    for p in job.glob('stop*'):
        if p.is_file():shutil.copy2(p,dest/p.name)
    for p in job.glob('captures/*/*'):
        if p.is_file() and (p.suffix in ('.txt','.json','.ep') or p.name.endswith('.offline.txt')):
            target=dest/'captures'/p.relative_to(job/'captures');target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,target)
manifest={str(p.relative_to(sealed)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sealed.rglob('*') if p.is_file()}
(sealed/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps([dict(label=r['label'],cpuset=r['cpuset'],commits=r['commits'],wall=r['wall'],exits=r['exits'],classification=r['classification']) for r in rows],indent=2))
