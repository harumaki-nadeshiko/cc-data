#!/usr/bin/env python3
"""Extract reproducible mapping/ELF and corruption-chain evidence without guessing."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import struct
assert Path('/.dockerenv').exists()
root = Path(__file__).resolve().parents[2]
out = root / 'build/mysql_dsm/loader-analysis'
out.mkdir(exist_ok=True)
rootfs = root / 'apps/phase3/transparent/mysql-rootfs'
files = [rootfs/'usr/sbin/mysqld', rootfs/'usr/lib/ld-linux-aarch64.so.1',
         rootfs/'usr/lib64/libc.so.6', root/'build/mysql_dsm/thread_probe.dynamic.arm']
manifest = {}
for path in files:
    text = subprocess.check_output(['aarch64-linux-gnu-readelf','-h','-l','-d',str(path)],text=True)
    (out/(path.name+'.elf.txt')).write_text(text)
    manifest[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
disasm = subprocess.check_output(['aarch64-linux-gnu-objdump','-d','--start-address=0x8f5a0',
                                 '--stop-address=0x8f620',str(rootfs/'usr/lib64/libc.so.6')],text=True)
(out/'fault-disassembly.txt').write_text(disasm)
symbols = subprocess.check_output(['aarch64-linux-gnu-readelf','-Ws',str(rootfs/'usr/lib64/libc.so.6')],text=True)
selected_symbols = [line for line in symbols.splitlines() if any(x in line for x in ('__curbrk', 'sysmalloc', 'main_arena'))]
(out/'libc-symbols.txt').write_text('\n'.join(selected_symbols)+'\n')
stale = struct.unpack_from('<Q', (rootfs/'etc/ld.so.cache').read_bytes(), 0x710)[0]
(out/'stale-cache-word.json').write_text(json.dumps(dict(cache_offset='0x710', value=hex(stale),
    libc_bss_va='0x3fff60d710', reused_pa='0x6f80000', fault_va='0x1138'),indent=2)+'\n')
text = (root/'build/mysql_dsm/loader-calls.log').read_text()
lines = text.splitlines()
selected = [(i,s) for i,s in enumerate(lines,1) if any(tag in s for tag in ('[P5-BIAS]', '[P5-MMAP]', '[P5-FAULT]', '[P5-REG]'))]
(out/'loader-events.txt').write_text('\n'.join(f'{i}: {s}' for i,s in selected)+'\n')
(out/'fault-page-table.txt').write_text('\n'.join(s for s in lines if '[P5-PTE]' in s)+'\n')
chain = [(i,s) for i,s in enumerate(lines,1) if (
    '[P5-CALL]' in s and ('name=munmap' in s or 'name=brk' in s)) or
    ('[P5-ALLOC]' in s and any('pa='+pa in s for pa in ('6f80000','6f81000','6f82000','6f83000'))) or
    ('[P5-FAULT]' in s)]
proof = (root/'build/mysql_dsm/loader-free-proof.log').read_text().splitlines()
(out/'corruption-chain.txt').write_text('ORIGINAL:\n'+'\n'.join(f'{i}: {s}' for i,s in chain)+
    '\nFIXED TARGET DIAGNOSTIC:\n'+'\n'.join(f'{i}: {s}' for i,s in enumerate(proof,1) if '[P5-FREE]' in s)+'\n')
(out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(out)
