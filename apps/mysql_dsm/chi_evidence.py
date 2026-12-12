#!/usr/bin/env python3
"""Stream compressed architecture logs into bounded, auditable summaries."""
import gzip
import json
from pathlib import Path
import re
import sys
assert Path('/.dockerenv').exists()
out=Path(sys.argv[1]);summary={}
for path in sorted(out.glob('*.log.gz')):
    counts={};last={};max_snapshot=0;sample=None;sql=0
    try:
        for lineno,line in enumerate(gzip.open(path,'rt',errors='replace'),1):
            for key in ('P3-DEVICE','P3-SYSCALL-FIRST','ORDER-STATE','NODE-STATE','UBCC-STATE',
                        'HOME-ORDER-STATE','HA-STATE','P3-THREAD-SAMPLE','P5-CHI','P3-ENOSYS'):
                if '['+key+']' in line or (key=='P5-CHI' and 'P5-CHI' in line):
                    counts[key]=counts.get(key,0)+1;last[key]=dict(line=lineno,text=line.strip()[:1800])
            if '[P3-DEVICE]' in line and ' op=fsync ' in line: counts['fsync']=counts.get('fsync',0)+1
            if 'phase=SNAPSHOT' in line:
                m=re.search(r'totalEntries=(\d+)',line)
                if m and int(m[1])>max_snapshot:
                    max_snapshot=int(m[1]);sample=dict(line=lineno,text=re.sub(r'accesses=\S+','accesses=<retained in full log>',line.strip()))
            if any(k in line for k in ('fatal:','panic:','Traceback','Error:')):
                last['failure']=dict(line=lineno,text=line.strip()[:1800])
    except EOFError:
        last['incomplete_gzip']=True
    summary[path.name]=dict(counts=counts,last=last,max_fence_snapshot_entries=max_snapshot,snapshot_example=sample)
(out/'evidence-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
print(json.dumps(summary,indent=2))
