"""Read-only progress watcher; requests host snapshots without changing guest state."""
import argparse
import json
from pathlib import Path
import re
import time

assert Path('/.dockerenv').exists()
p=argparse.ArgumentParser();p.add_argument('root',type=Path);p.add_argument('--hours',type=float,default=13);a=p.parse_args()
out=a.root/'diagnostic-watch';out.mkdir(exist_ok=True)
previous={};deadline=time.time()+a.hours*3600
while time.time()<deadline:
    rows=[]
    for job in sorted((a.root/'jobs').glob('diagnose09-*')):
        for run in (job/'build/tigon').glob('sim-*'):
            if (run/'result.json').exists():continue
            commits={};tick=0;insts=0
            for f in run.glob('node*/guest.log'):
                cs=re.findall(r'P6 TXN .*committed=(\d+)',f.read_text());commits[f.parent.name]=int(cs[-1]) if cs else 0
            for f in run.glob('*-pc.jsonl'):
                per={}
                for line in f.open():
                    try:x=json.loads(line);per[x['cpu']]=x
                    except ValueError:continue
                for x in per.values():tick=max(tick,int(x['tick'] or 0));insts+=int(x['insts'])
            key=str(run);old=previous.get(key);now=time.time()
            if not old or old['commits']!=commits:
                changed=now
            else:changed=old['changed']
            still=now-changed
            row=dict(job=job.name,run=key,wall=now,commits=commits,tick=tick,insts=insts,changed=changed,no_commit_seconds=still)
            if tick>=30000000000 and (not old or now-old.get('captured',0)>=900):
                request=job/'ru-capture.request';request.touch()
                row['captured']=now
                row['capture_reason']='commit_stall' if still>=900 else 'same_stage_control'
            else:row['captured']=old.get('captured',0) if old else 0
            previous[key]=row;rows.append(row)
    (out/'status.json').write_text(json.dumps(rows,indent=2)+'\n')
    with (out/'samples.jsonl').open('a') as f:f.write(json.dumps(rows)+'\n')
    time.sleep(120)
