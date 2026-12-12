"""Decode observer snapshots offline; never attaches to or writes live guest."""
from pathlib import Path
import os
import subprocess
assert Path('/.dockerenv').exists()
root=Path('/campaign')
for job in sorted((root/'jobs').glob('diagnose09-*-observe-v2')):
    for text in sorted(job.glob('ru-snapshot*.txt')):
        prefix=text.with_suffix('');out=prefix.with_suffix('.state.txt')
        if out.exists() or 'END bytes=' not in text.read_text():continue
        subprocess.run(['python3',str(root/'ru_snapshot_core.py'),str(prefix)],check=True)
        env=dict(os.environ,RU_GUEST_ELF=str(job/'build/tigon/bench_ycsb.elf'),RU_GUEST_CORE=str(prefix.with_suffix('.core')))
        with out.open('w') as f:
            subprocess.run(['gdb-multiarch','-q','-batch','-x',str(root/'ru_offline_state.gdb')],env=env,stdout=f,stderr=subprocess.STDOUT,check=True)
        print(out,flush=True)
