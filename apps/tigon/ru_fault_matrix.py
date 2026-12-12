"""Run explicit two-node RU faults and require both fault and recovery evidence."""
import argparse
import json
from pathlib import Path
import re
import subprocess

assert Path('/.dockerenv').exists(), 'Docker required'
ROOT=Path(__file__).resolve().parents[2]
p=argparse.ArgumentParser();p.add_argument('--candidate',default='stage3-candidate-03');a=p.parse_args()
base=ROOT/'build/tigon/existing-sharer-ru-20261113'
out=base/('fault-matrix-'+a.candidate);out.mkdir(exist_ok=False)
cases=[('on-read-drop',1,'ReadResp',4,'drop',0,1),
       ('on-clear-drop',1,'ClearResp',4,'drop',0,1),
       ('split-read-drop10',0,'ReadResp',5,'drop',0,10),
       ('split-clear-drop',0,'ClearResp',5,'drop',0,1),
       ('split-upgrade-drop',0,'UpgradeResp',6,'drop',0,1),
       ('split-read-duplicate',0,'ReadResp',5,'dup',0,2),
       ('split-upgrade-late',0,'UpgradeResp',6,'delay',20000000,1)]
rows=[]
for label,on,kind,rid,action,delay,count in cases:
    before=set((ROOT/'build/tigon').glob('sim-*'))
    cmd=['python3','apps/tigon/run_sim.py','--nodes','2','--workload','components',
        '--binary',str(base/'ru_line.elf'),'--ru-combine',str(on),'--ru-hnf-combine','1',
        '--fault-rules',f'{label}:{kind}:1:0:0x10018300000:{action}:{delay}:{count}',
        '--fault-req-id',str(rid),'--gem5',str(base/a.candidate/'gem5.fast'),
        '--ubio',str(base/a.candidate/'ubio'),'--timeout','300','--file-limit-mib','32']
    with (out/(label+'.log')).open('w') as stream:
        code=subprocess.call(cmd,cwd=ROOT,stdout=stream,stderr=subprocess.STDOUT)
    runs=set((ROOT/'build/tigon').glob('sim-*'))-before
    if len(runs)!=1: raise RuntimeError('ambiguous run')
    run=runs.pop();receipt=json.loads((run/'result.json').read_text())
    triggers=[];recovery=[];blocks=[]
    for path in run.glob('*.log'):
        with path.open(errors='replace') as stream:
            for line in stream:
                if '[UBFAULT-TRIGGER]' in line and f"rule='{label}'" in line:
                    triggers.append(line.strip())
                if '[RU-RECOVERY]' in line and '0x10018300000' in line:
                    recovery.append(line.strip())
                if '[RU-RECOVERY-BLOCKED]' in line: blocks.append(line.strip())
    hit=any(re.search(r'\breqId='+str(rid)+r'\b',s) for s in triggers)
    finished=on==1 or any('phase=complete' in s for s in recovery)
    row=dict(label=label,command=cmd,run=str(run),returncode=code,
        functional_pass=receipt['passed'],fault_hit=hit,recovery_complete=finished,
        passed=receipt['passed'] and hit and finished,triggers=triggers,
        recovery=recovery,blocked_receipts=blocks)
    rows.append(row)
    (out/'results.json').write_text(json.dumps(rows,indent=2)+'\n')
    print(label,row['passed'],run,flush=True)
