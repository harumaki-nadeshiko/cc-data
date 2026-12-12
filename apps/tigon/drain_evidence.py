"""Summarize actual drain receipts; never infer success from clock progress."""
import argparse
import hashlib
import json
from pathlib import Path
import re

assert Path('/.dockerenv').exists(), 'Docker required'
root = Path(__file__).resolve().parents[2]
p = argparse.ArgumentParser()
p.add_argument('runs', nargs='+', type=Path)
a = p.parse_args()
rows = []
for run in a.runs:
    receipt = json.loads((run/'result.json').read_text())
    row = dict(run=str(run.relative_to(root) if run.is_absolute() else run),
        workload=receipt['workload'], nodes=receipt['nodes'],
        passed=receipt['passed'], wall_seconds=receipt['elapsed_seconds'],
        checks=receipt['checks'], sha256=receipt['sha256'], per_node=[])
    for n in range(receipt['nodes']):
        log = (run/('gem5-%d.log'%n)).read_text()
        metric = dict(receipt.get('drain_metrics', {}).get(str(n), {}))
        metric['node'] = n
        for key in ('ORDER-STATE', 'NODE-STATE', 'UBCC-STATE'):
            text = (run/('ubio-%d.log'%n)).read_text() if key == 'UBCC-STATE' else log
            states = re.findall(r'\['+key+r'\].*', text)
            metric[key] = states[-1] if states else None
        if 'tick_frequency' in metric:
            freq = metric['tick_frequency']
            metric['sim_seconds'] = metric['end_tick']/freq
            metric['drain_sim_seconds'] = metric['drain_ticks']/freq
            metric['drain_fraction'] = metric['drain_ticks']/metric['exit_tick']
        row['per_node'].append(metric)
    rows.append(row)
source = root/'build/tigon/isolated/gem5/src'
baseline = root/'apps/phase3/transparent/work/gem5/src'
differences = []
for path in source.rglob('*'):
    if path.is_file():
        rel = path.relative_to(source)
        other = baseline/rel
        if not other.exists() or path.read_bytes() != other.read_bytes():
            differences.append(str(rel))
summary = dict(scope='P6 exit/global-drain only; not full P6 or P7 acceptance',
    results=rows, isolated_source_differences=sorted(differences),
    patch_sha256=hashlib.sha256((root/'apps/tigon/o3_drain_lifecycle.patch').read_bytes()).hexdigest())
out = root/'build/tigon/drain-study/summary.json'
out.write_text(json.dumps(summary, indent=2)+'\n')
for row in rows:
    print(row['workload'], row['nodes'], row['passed'], row['wall_seconds'])
    for metric in row['per_node']:
        print({k:v for k,v in metric.items() if k not in ('ORDER-STATE','NODE-STATE','UBCC-STATE')})
print('Source differences:', differences)
print('Evidence:', out)
