#!/usr/bin/env python3
import json
from pathlib import Path
import re
import subprocess
import sys
assert Path('/.dockerenv').exists()
d=Path(sys.argv[1]);text=(d/'gdb-snapshot.txt').read_text();lines=text.splitlines()
parts={}
for name,start,end in [('demand',37,356),('snoop',1058,1385),('response',35006,35097),('cpu7',36792,36840)]:
    parts[name]=dict(start=start,end=end,text='\n'.join(lines[start-1:end]))
pcs={}
for m in re.finditer(r'\nCPU (\d+)\n(.*?)(?=\nCPU \d+\n|\Z)',text,re.S):
    pc=re.search(r'_pc = (\d+)',m[2])
    if pc:pcs[m[1]]=hex(int(pc[1]))
parts['architectural_pcs']=pcs
(d/'gdb-key-snapshots.json').write_text(json.dumps(parts,indent=2)+'\n')
print(json.dumps(pcs,indent=2))
