"""Collect actual receipts, protocol terminal states and source identities."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

assert Path('/.dockerenv').exists(), 'Docker required'
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT/'build/tigon'
result = {}
for f in sorted(OUT.glob('*/result.json')):
    item = json.loads(f.read_text())
    row = dict(passed=item['passed'], backend=item['backend'], checks=item['checks'])
    for field in ('scope', 'workload', 'nodes', 'elapsed_seconds', 'exits', 'exits_before_cleanup'):
        if field in item: row[field] = item[field]
    row['ubcc_final'] = {}
    for log in sorted(f.parent.glob('ubio-*.log')):
        states = re.findall(r'\[UBCC-STATE\].*', log.read_text(errors='replace'))
        if states:
            row['ubcc_final'][log.name] = states[-1]
    row['guest_evidence'] = {}
    for log in sorted(f.parent.glob('node*.log')):
        text = log.read_text(errors='replace')
        row['guest_evidence'][log.name] = [s for s in text.splitlines() if any(x in s for x in (
            '] commit:', 'TPC-C consistency check passed!', 'Check failed:', 'Disk Sync Stats:'))]
    result[f.parent.name] = row
files = [f for f in (ROOT/'apps/tigon').glob('*') if f.is_file()]
files += list((ROOT/'apps/tigon/configs').glob('*.json'))
files += [f for f in OUT.glob('*') if f.is_file() and (f.suffix == '.elf' or f.name in ('bench_tpcc', 'bench_ycsb', 'components', 'epoch_test', 'overlay-manifest.json', 'dependencies.json'))]
files += [ROOT/'apps/tigon/upstream/dependencies/cxlalloc/libcxlalloc_static.a',
          ROOT/'apps/dsm/platform.h', ROOT/'apps/dsm/dsm.h', ROOT/'configs/dsm_smoke.py']
receipt = dict(runs=result,
    upstream=subprocess.check_output(['git','-C',str(ROOT/'apps/tigon/upstream'),'rev-parse','HEAD'], text=True).strip(),
    sha256={str(f.relative_to(ROOT)):hashlib.sha256(f.read_bytes()).hexdigest() for f in files},
    epoch_component_log=(ROOT/'build/tigon-epoch.log').read_text(),
    full_database_recovery='NOT_IMPLEMENTED', formal_roi='NOT_RUN')
(OUT/'evidence-summary.json').write_text(json.dumps(receipt, indent=2)+'\n')
for name, item in result.items():
    print(name, 'PASS' if item['passed'] else 'NONPASS', item['backend'])
print('Evidence:', OUT/'evidence-summary.json')
