"""Offline first-failure snapshot decoding; no live process operations."""
from pathlib import Path
import os
import subprocess
assert Path('/.dockerenv').exists()
root=Path('/campaign');job=root/'until-fail09/uf09-b01-r01-64off'
for p in sorted(job.glob('captures/*/gem5-*.snapshot.txt')):
    if 'END bytes=' not in p.read_text():continue
    prefix=str(p)[:-4]
    subprocess.run(['python3',str(root/'ru_snapshot_core.py'),prefix],check=True)
    env=dict(os.environ,RU_GUEST_ELF=str(job/'build/tigon/bench_ycsb.elf'),RU_GUEST_CORE=prefix+'.core')
    out=Path(prefix+'.offline.txt')
    with out.open('w') as f:
        subprocess.run(['gdb-multiarch','-q','-batch','-x',str(root/'ru_offline_state.gdb')],env=env,stdout=f,stderr=subprocess.STDOUT,timeout=60)
    print(out,flush=True)
