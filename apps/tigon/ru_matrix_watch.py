"""Read-only Docker audit of isolated RU jobs; no lifecycle interventions."""
import argparse
import json
from pathlib import Path
import re
import time

assert Path('/.dockerenv').exists(), 'Docker required'
p=argparse.ArgumentParser();p.add_argument('root',type=Path);a=p.parse_args()
rows=[]
for job in sorted((a.root/'jobs').iterdir()):
    for run in sorted((job/'build/tigon').glob('sim-*')):
        receipt=json.loads((run/'result.json').read_text()) if (run/'result.json').exists() else None
        commits={};last_phase={}
        for guest in run.glob('node*/guest.log'):
            text=guest.read_text(errors='replace')
            commits[guest.parent.name]=len(re.findall(r'P6 TXN .*committed=',text))
            phases=re.findall(r'P6 PHASE .*phase=(\w+)',text)
            last_phase[guest.parent.name]=phases[-1] if phases else None
        recovery={};problems=[]
        for path in run.glob('gem5-*.log'):
            counts={}
            with path.open(errors='replace') as stream:
                for line in stream:
                    if '[RU-RECOVERY]' in line:
                        m=re.search(r'phase=(\w+)',line)
                        if m: counts[m.group(1)]=counts.get(m.group(1),0)+1
                    if 'panic:' in line or 'fatal:' in line: problems.append(line.strip())
            recovery[path.name]=counts
        rows.append(dict(label=job.name,run=str(run),status=('PASS' if receipt['passed'] else 'NONPASS') if receipt else 'RUNNING',
            commits=commits,last_phase=last_phase,recovery=recovery,problems=problems,
            wall=receipt['elapsed_seconds'] if receipt else None,
            failures={n:[k for k,v in c.items() if not v] for n,c in receipt['checks'].items()} if receipt else {}))
(a.root/'matrix-summary.json').write_text(json.dumps(dict(timestamp=time.time(),runs=rows),indent=2)+'\n')
for row in rows: print(row['label'],row['status'],row['commits'],row['problems'])
