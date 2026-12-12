"""Decode selected bounded campaign captures offline within analysis container."""
from pathlib import Path
import os
import subprocess

assert Path('/.dockerenv').exists()
root=Path('/campaign');base=root/'until-fail09-memory-v2';out=base/'capture-analysis';out.mkdir(exist_ok=True)
for index in (5,14,25,28):
    jobs=list(base.glob(f'uf09m2-b*-r{index:02d}-64off'))
    if not jobs:continue
    job=jobs[0];captures=sorted((job/'captures').glob('*'))
    selected=captures if len(captures)<=2 else [captures[0],captures[-1]]
    for cap in selected:
        for text in sorted(cap.glob('gem5-*.snapshot.txt')):
            if 'END bytes=' not in text.read_text():continue
            prefix=str(text)[:-4]
            subprocess.run(['python3',str(root/'ru_snapshot_core.py'),prefix],check=True,timeout=60)
            dest=out/(job.name+'-'+cap.name+'-'+text.name.replace('.txt','.offline.txt'))
            env=dict(os.environ,RU_GUEST_ELF=str(job/'build/tigon/bench_ycsb.elf'),RU_GUEST_CORE=prefix+'.core')
            with dest.open('w') as f:
                rc=subprocess.call(['gdb-multiarch','-q','-batch','-ex','set may-call-functions off','-x',str(root/'ru_offline_state.gdb')],env=env,stdout=f,stderr=subprocess.STDOUT,timeout=90)
            print(dest,rc,flush=True)
