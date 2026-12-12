#!/usr/bin/env python3
"""Independently recheck captured CHI SQL state and meaningful oracle mutations."""
import argparse
import copy
import json
from pathlib import Path
import shutil
import tempfile
from verify import verify

assert Path('/.dockerenv').exists(), 'Docker-only'
p=argparse.ArgumentParser()
p.add_argument('directory',type=Path)
p.add_argument('--negative',action='store_true')
a=p.parse_args()
out=a.directory
result=json.loads((out/'result.json').read_text())
assert result['mode']=='recover'
queries={'SELECT id,balance,version FROM p5.accounts ORDER BY id':'accounts',
         'SELECT xid,data_sql FROM p5.receipts':'receipts',
         'SELECT xid FROM p5.aborts':'aborts','XA RECOVER':'xa-final'}
captured={}
for n in range(result['nodes']):
    d=out/f'run{n}/n{n}'
    assert (d/'xa-before-restart.tsv').read_bytes()==(d/'xa-after-restart.tsv').read_bytes()
    for query,name in queries.items():
        captured[n,query]=[line.split('\t') for line in (d/(name+'.tsv')).read_text().splitlines()]
assert not (out/'run0/n0/xa-cut2.tsv').read_text()
assert len((out/'run1/n1/xa-cut2.tsv').read_text().splitlines())==1
with tempfile.TemporaryDirectory(prefix='p5-chi-verify-') as temp:
    temp=Path(temp)
    for n in range(result['nodes']):
        for pattern in ('*.tsv','decision*.log'):
            for f in (out/f'run{n}').glob(pattern):shutil.copy2(f,temp/f.name)
    def check(data):
        return verify(temp,result['nodes'],51001,5,lambda n,q:data[n,q])
    checked=check(captured)
    negative=[]
    if a.negative:
        for label,q,mutate in (
            ('balance','SELECT id,balance,version FROM p5.accounts ORDER BY id',lambda r:r[0].__setitem__(1,'99999')),
            ('receipt','SELECT xid,data_sql FROM p5.receipts',lambda r:r.pop()),
            ('tombstone','SELECT xid FROM p5.aborts',lambda r:r.pop()),
            ('prepared XA','XA RECOVER',lambda r:r.append(['1','6','0','orphan']))):
            altered=copy.deepcopy(captured);mutate(altered[0,q])
            try:check(altered)
            except AssertionError:negative.append(label)
            else:raise AssertionError('false PASS '+label)
    report=dict(verification=checked,xa_restart_exact=True,partial_commit_observed=True,
                rejected_mutations=negative)
    (out/'independent-verification.json').write_text(json.dumps(report,indent=2)+'\n')
    print(json.dumps(report,indent=2))
