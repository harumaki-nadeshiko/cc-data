#!/usr/bin/env python3
"""Check full versus summary diagnostics against the same real CHI probe."""
import gzip
import json
from pathlib import Path
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]/'build/mysql_dsm'
report={}
for name,full in [('es0',False),('es1',True)]:
    d=root/name;r=json.loads((d/'result.json').read_text());assert r['passed']
    counts=[]
    for n in range(2):
        text=gzip.open(d/f'gem5{n}.log.gz','rt').read()
        c=dict(expanded=text.count('accesses='),summary=text.count('[ORDER-FENCE-SUMMARY]'),
               order_files=len(list((d/'order').glob(f'order-node{n}.oev.gz'))))
        assert (c['expanded']>0 and c['order_files']==1) if full else (c['expanded']==0 and c['summary']>0 and c['order_files']==0)
        counts.append(c)
        if full:
            assert (d/f'node{n}/p5.log').read_text()==(root/'es0'/f'node{n}/p5.log').read_text()
    report[name]=counts
(root/'evidence-modes.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
