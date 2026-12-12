"""Offline first/last live captures for four-way32GiB campaign."""
from pathlib import Path
import os
import subprocess
assert Path('/.dockerenv').exists()
root=Path('/campaign');base=root/'until-fail09-4way32g';out=base/'capture-analysis';out.mkdir(exist_ok=True)
for job in sorted(base.glob('uf09q32-*')):
    caps=sorted((job/'captures').glob('*'))
    for cap in ([caps[0],caps[-1]] if len(caps)>1 else caps):
        for p in cap.glob('gem5-*.snapshot.txt'):
            if 'END bytes=' not in p.read_text():continue
            dest=out/(job.name+'-'+cap.name+'-'+p.name.replace('.txt','.offline.txt'))
            if dest.exists():continue
            prefix=str(p)[:-4]
            subprocess.run(['python3',str(root/'ru_snapshot_core.py'),prefix],check=True)
            env=dict(os.environ,RU_GUEST_ELF=str(job/'build/tigon/bench_ycsb.elf'),RU_GUEST_CORE=prefix+'.core')
            with dest.open('w') as f:subprocess.run(['gdb-multiarch','-q','-batch','-ex','set may-call-functions off','-x',str(root/'ru_offline_state.gdb')],env=env,stdout=f,stderr=subprocess.STDOUT,timeout=90)
            print(dest)
