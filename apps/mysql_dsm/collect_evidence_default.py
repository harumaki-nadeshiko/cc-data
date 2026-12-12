#!/usr/bin/env python3
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2];build=root/'build/mysql_dsm'
dest=root/'apps/mysql_dsm/evidence/evidence-default-20261110'
dest.mkdir(parents=True,exist_ok=True)
summary={}
for name in ('es0','es1','esr','em1'):
    source=build/name;target=dest/name;target.mkdir(exist_ok=True)
    r=json.loads((source/'result.json').read_text());nodes={}
    for n in range(2):
        counts=dict(device=0,fsync=0,expanded=0,summary=0,threads_peak=0);last={};live=0
        with (target/f'node{n}-failure.txt').open('w') as fault:
            for i,line in enumerate(gzip.open(source/f'gem5{n}.log.gz','rt',errors='replace'),1):
                if '[P3-THREAD-SAMPLE]' in line:counts['threads_peak']=max(counts['threads_peak'],live);live=0
                if '[P3-THREAD]' in line and (' status=0 ' in line or ' status=1 ' in line):live+=1
                if '[P3-DEVICE]' in line:
                    counts['device']+=1;counts['fsync']+=' op=fsync ' in line;last['device']=line.strip()
                counts['expanded']+='accesses=' in line
                counts['summary']+='[ORDER-FENCE-SUMMARY]' in line
                if '[ORDER-STATE]' in line:last['order']=line.strip()
                if 'panic:' in line or 'system.cpu07.l2 time:' in line or 'Program aborted at tick' in line:
                    fault.write(f'{i}: {line}');last['failure']=line.strip()
        counts['threads_peak']=max(counts['threads_peak'],live)
        nodes[n]=dict(counts=counts,last=last)
    summary[name]=dict(result=r,nodes=nodes)
    for pattern in ('*.json','*.jsonl','*.summary.log','node*/*.log','node*/*.err','node*/stats.txt','run*/n*/server*.err'):
        for path in source.glob(pattern):
            to=target/path.relative_to(source);to.parent.mkdir(parents=True,exist_ok=True)
            if path.name=='stats.txt':
                # Remove only this collector's incomplete duplicate, retain original.
                to.unlink(missing_ok=True)
                with path.open('rb') as src,gzip.open(str(to)+'.gz','wb',compresslevel=1) as dst:
                    shutil.copyfileobj(src,dst)
            else:shutil.copy2(path,to)
    summary[name]['full_trace_sha256']={str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in source.glob('*.log.gz')}
for name in ('order-evidence.patch','evidence-modes.json','chi-gem5-build.json','chi-gem5-build.log'):
    shutil.copy2(build/name,dest/name)
(dest/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps({name:v['nodes'] for name,v in summary.items()},indent=2))
