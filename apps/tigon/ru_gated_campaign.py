"""Docker-only staged regression: failures block dependent jobs, never restart nodes."""
import argparse
import json
from pathlib import Path
import subprocess
import time

assert Path('/.dockerenv').exists(), 'Docker required'
root=Path(__file__).resolve().parents[2]
p=argparse.ArgumentParser();p.add_argument('--combine',choices=('0','1'),required=True)
p.add_argument('--candidate',default='stage3-candidate-09');p.add_argument('--dependency',type=Path)
p.add_argument('--cases',default='2:1:64,2:1:128,2:2:32,4:1:32,8:1:32')
a=p.parse_args()
out=root/'gated';out.mkdir(exist_ok=False)
while a.dependency and not (a.dependency/'result.json').exists():
    (out/'status.json').write_text(json.dumps(dict(status='WAIT_STAGE1',dependency=str(a.dependency)))+'\n')
    time.sleep(60)
if a.dependency and not json.loads((a.dependency/'result.json').read_text())['passed']:
    (out/'status.json').write_text(json.dumps(dict(status='BLOCKED_STAGE1_FAIL',dependency=str(a.dependency)))+'\n')
    raise SystemExit(1)
rows=[]
for nodes,sockets,tx in [tuple(map(int,c.split(':'))) for c in a.cases.split(',')]:
    label='latest-%dn%ds-%dtx-on%s'%(nodes,sockets,tx,a.combine)
    (out/'status.json').write_text(json.dumps(dict(status='RUNNING',label=label))+'\n')
    command=['python3','apps/tigon/ru_campaign.py','--label',label,'--combine',a.combine,
             '--nodes',str(nodes),'--sockets',str(sockets),'--transactions',str(tx),'--candidate',a.candidate]
    code=subprocess.call(command,cwd=root)
    rows.append(dict(label=label,returncode=code,command=command))
    (out/'results.json').write_text(json.dumps(rows,indent=2)+'\n')
    # Matrix cells are independent acceptance observations, not protocol
    # prerequisites. Preserve failures and continue the other topologies.
(out/'status.json').write_text(json.dumps(dict(status='COMPLETE',passed=all(r['returncode']==0 for r in rows)))+'\n')
