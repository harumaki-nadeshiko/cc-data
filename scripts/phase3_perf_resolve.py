#!/usr/bin/env python3
"""Resolve perf's deleted-binary offsets against the preserved exact ELF."""
import argparse
import bisect
from collections import defaultdict
from pathlib import Path
import re
import subprocess
import struct

assert Path('/.dockerenv').exists()
p=argparse.ArgumentParser()
p.add_argument('report')
p.add_argument('binary')
p.add_argument('output')
a=p.parse_args()
elf=Path(a.binary).read_bytes()
phoff=struct.unpack_from('<Q',elf,32)[0]
phsize,phnum=struct.unpack_from('<HH',elf,54)
segments=[]
for i in range(phnum):
    typ,flags,off,va,pa,fs,ms,al=struct.unpack_from('<II6Q',elf,phoff+i*phsize)
    if typ==1 and flags&1: segments.append((off,off+fs,va-off))
symbols=[]
for line in subprocess.check_output(['nm','-n','-C',a.binary],text=True).splitlines():
    m=re.match(r'([0-9a-f]+) [tTwW] (.*)',line)
    if m: symbols.append((int(m[1],16),m[2]))
symbols.sort()
addresses=[x[0] for x in symbols]
totals=defaultdict(float)
for line in Path(a.report).read_text().splitlines():
    m=re.match(r'\s*([\d.]+)%\s+\S+\s+(.+?)\s+\[.\]\s+(.+)',line)
    if not m: continue
    name=m[3]
    if 'gem5' in m[2] and name.startswith('0x'):
        offset=int(name,16)
        addr=next((offset+delta for lo,hi,delta in segments if lo<=offset<hi),offset)
        i=bisect.bisect_right(addresses,addr)-1
        if i>=0: name=symbols[i][1]
    totals[(m[2],name)]+=float(m[1])
text='Aggregated printed self percentages (rounding applies); preserved ELF symbol offsets.\n'
text+='\n'.join(f'{v:7.2f}% {dso} {name}' for (dso,name),v in sorted(totals.items(),key=lambda x:-x[1]))+'\n'
Path(a.output).write_text(text)
print('\n'.join(text.splitlines()[:35]))
