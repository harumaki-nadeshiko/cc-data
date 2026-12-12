"""Translate a read-only observer snapshot to an AArch64 ELF core for offline gdb."""
import argparse
from pathlib import Path
import struct

p=argparse.ArgumentParser();p.add_argument('snapshot',type=Path);a=p.parse_args()
prefix=a.snapshot
text=Path(str(prefix)+'.txt');binary=Path(str(prefix)+'.bin');core=Path(str(prefix)+'.core')
lines=text.read_text().splitlines()
pages=[];threads=[]
for line in lines:
    t=line.split()
    if t[0]=='THREAD':
        cpu,pid,status,insts=map(int,t[1:5]);pc=int(t[5],16)
        regs=[int(v,16) for v in t[6:]]
        assert len(regs)==32
        threads.append((cpu,pid,regs[:31]+[regs[31],pc,0]))
    if t[0]=='PAGE':pages.append((int(t[1],16),int(t[3])))
notes=b''
for cpu,pid,regs in threads:
    pr=bytearray(392);struct.pack_into('<i',pr,32,pid)
    struct.pack_into('<34Q',pr,112,*regs)
    note=struct.pack('<III',5,len(pr),1)+b'CORE\0\0\0\0'+pr
    notes+=note+b'\0'*((-len(note))%4)
phnum=1+len(pages);start=64+56*phnum
header=struct.pack('<16sHHIQQQIHHHHHH',b'\x7fELF\x02\x01\x01'+b'\0'*9,4,183,1,0,64,0,0,64,56,phnum,0,0,0)
ph=[struct.pack('<IIQQQQQQ',4,0,start,0,0,len(notes),len(notes),4)]
offset=start+len(notes)
for va,source in pages:
    ph.append(struct.pack('<IIQQQQQQ',1,7,offset,va,0,4096,4096,1));offset+=4096
with core.open('wb') as out,binary.open('rb') as memory:
    out.write(header+b''.join(ph)+notes)
    for va,source in pages:memory.seek(source);out.write(memory.read(4096))
print(core,len(threads),'threads',len(pages),'pages')
