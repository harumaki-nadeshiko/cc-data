"""Bounded Docker-only receipt watcher; continues independent cells after failure."""
import argparse
import json
from pathlib import Path
import subprocess
import time

assert Path('/.dockerenv').exists(), 'Docker required'
p=argparse.ArgumentParser();p.add_argument('root',type=Path);p.add_argument('--hours',type=float,default=13)
p.add_argument('--interval',type=int,default=300);a=p.parse_args()
deadline=time.time()+a.hours*3600
while time.time()<deadline:
    subprocess.run(['python3',str(a.root/'ru_matrix_audit.py'),str(a.root)],check=True)
    if (a.root/'ru_matrix_report.py').exists():
        subprocess.run(['python3',str(a.root/'ru_matrix_report.py'),str(a.root)],check=True)
    data=json.loads((a.root/'matrix-summary.json').read_text())
    if all(c['status'] in ('PASS','FAIL') for c in data['cells']):
        (a.root/'matrix-complete.json').write_text(json.dumps(dict(timestamp=time.time(),cells=data['cells']),indent=2)+'\n')
        break
    time.sleep(a.interval)
else:
    (a.root/'matrix-watch-deadline.json').write_text(json.dumps(dict(timestamp=time.time(),blocker='missing terminal result.json',cells=data['cells']),indent=2)+'\n')
