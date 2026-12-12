"""Summarize task-scoped diff counts and run receipts; no simulation actions."""
import json
from pathlib import Path
import re
import subprocess

ROOT=Path(__file__).resolve().parents[2]
base=ROOT/'build/tigon/existing-sharer-ru-20261113'
stats={s:json.loads((base/s/'diffstat.json').read_text()) for s in ('stage1','stage2','stage3') if (base/s/'diffstat.json').exists()}
runs=[]
for log in sorted(base.glob('*.log')):
    text=log.read_text(errors='replace')
    m=re.search(r'Evidence: /work/(\S+)',text)
    if not m: continue
    path=ROOT/m.group(1)/'result.json'
    if not path.exists(): continue
    r=json.loads(path.read_text())
    runs.append(dict(label=log.stem,run=m.group(1),passed=r['passed'],wall=r['elapsed_seconds'],
        failed_checks={n:[k for k,v in c.items() if not v] for n,c in r['checks'].items()}))
out=dict(branch=subprocess.check_output(['git','branch','--show-current'],cwd=ROOT,text=True).strip(),
         stages=stats,runs=runs)
(base/'implementation-summary.json').write_text(json.dumps(out,indent=2)+'\n')
print(json.dumps({s:{k:v[k] for k in ('added','deleted')} for s,v in stats.items()},indent=2))
for r in runs: print(r['label'],r['passed'],round(r['wall'],1),r['run'])
