"""Bounded read-only extraction of RU candidate receipts."""
import argparse
import json
from pathlib import Path

p=argparse.ArgumentParser();p.add_argument('run',type=Path);a=p.parse_args()
r=json.loads((a.run/'result.json').read_text())
print(json.dumps(dict(passed=r['passed'],wall=r['elapsed_seconds'],
    failures={n:[k for k,v in c.items() if not v] for n,c in r['checks'].items()}),indent=2))
for f in sorted(a.run.glob('*.log')):
    state=[];ru=[]
    with f.open(errors='replace') as stream:
        for line in stream:
            if '[UBCC-STATE]' in line or '[HOME-STATE]' in line: state=[line.strip()]
            if '[RU-' in line or 'panic:' in line or 'fatal:' in line: ru.append(line.strip())
    if ru or state:
        print(f.name, '\n'.join(ru[-16:]+state))
