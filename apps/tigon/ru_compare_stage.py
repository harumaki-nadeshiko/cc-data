"""Offline same-tick 64/128 comparison with original ELF DWARF."""
from pathlib import Path
import os
import subprocess
assert Path('/.dockerenv').exists()
root=Path('/campaign')
for tx in (64,128):
    job=root/f'jobs/diagnose09-off{tx}-observe-v2'
    for pid in (24,30):
        core=job/f'ru-snapshot-{pid}-42007708500.core'
        env=dict(os.environ,RU_GUEST_ELF=str(job/'build/tigon/bench_ycsb.elf'),RU_GUEST_CORE=str(core))
        out=root/f'compare-{tx}-{pid}-42g.txt'
        with out.open('w') as stream:
            subprocess.run(['gdb-multiarch','-q','-batch','-x',str(root/'ru_offline_state.gdb')],env=env,stdout=stream,stderr=subprocess.STDOUT,check=True)
        print(out)
