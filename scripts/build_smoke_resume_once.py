#!/usr/bin/env python3
"""One combined gem5 + ubio build; frozen prebuilt workloads are not rebuilt."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import phase1_artifacts as frozen


def main():
    if not Path('/.dockerenv').exists(): raise RuntimeError('Docker required')
    root=frozen.ROOT
    logs=root/'logs/smoke-resume-build-20261102'
    logs.mkdir(parents=True,exist_ok=False)
    source=frozen.source_snapshot()
    started=time.time()
    def run(name,cmd):
        with (logs/(name+'.log')).open('w') as stream:
            result=subprocess.run(cmd,cwd=root,stdout=stream,stderr=subprocess.STDOUT)
        return dict(name=name,exit_code=result.returncode,command=cmd)
    with ThreadPoolExecutor(max_workers=2) as pool:
        jobs=[pool.submit(run,'gem5',['scons','-C','gem5',str(root/'build/ARM/gem5.opt'),'-j24']),
              pool.submit(run,'ubio',['bash','scripts/build_ubio.sh'])]
        results=[j.result() for j in jobs]
    names=['build/ARM/gem5.opt','build/bin/ubio','build/bin/networksim','build/bin/barrier_manager']
    hashes={n:frozen.sha256(root/n) for n in names}
    record=dict(status='PASS' if all(r['exit_code']==0 for r in results) else 'FAIL',
        builds=results,source_sha256=source['sha256'],artifacts=hashes,
        build_count=dict(gem5=1,ubio=1),elapsed_sec=time.time()-started,
        source_unchanged=frozen.source_snapshot()['sha256']==source['sha256'])
    frozen.write_json(logs/'summary.json',record)
    (logs/'SHA256SUMS').write_text(''.join(d+'  '+n+'\n' for n,d in hashes.items()))
    print(json.dumps(record,indent=2),flush=True)
    return int(record['status']!='PASS' or not record['source_unchanged'])


if __name__=='__main__':sys.exit(main())
