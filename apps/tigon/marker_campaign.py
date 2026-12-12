"""Docker-only entrypoint for one immutable remote marker campaign cell."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import resource

assert Path('/.dockerenv').exists(), 'Docker required'
ROOT=Path(__file__).resolve().parents[2]
p=argparse.ArgumentParser();p.add_argument('--label',required=True)
p.add_argument('--nodes',type=int,required=True);p.add_argument('--sockets',type=int,default=1)
p.add_argument('--transactions',type=int,required=True)
a=p.parse_args()
# Cover runner-owned sidecars/receipts as well as simulator child outputs.
resource.setrlimit(resource.RLIMIT_FSIZE,(32<<20,32<<20))
resource.setrlimit(resource.RLIMIT_CORE,(0,0))
job=ROOT/'campaign'/a.label
job.mkdir(parents=True,exist_ok=False)
gem5=ROOT/'build/tigon/stability-study/gem5-validate.fast'
expected='25ceda152e41e2f167760e090c2d8be6da35bc9ce367f35487a02be1bf1efaff'
assert hashlib.sha256(gem5.read_bytes()).hexdigest()==expected
command=['python3','apps/tigon/run_sim.py','--nodes',str(a.nodes),'--sockets',str(a.sockets),
         '--workload','ycsb','--transactions',str(a.transactions),'--ycsb-cross-ratio','100',
         '--phase-markers','--drain','--timeout','43200','--file-limit-mib','32',
         '--run-limit-mib','512','--reserve-mib','2048']
before=set((ROOT/'build/tigon').glob('sim-*'))
started=time.time()
with (job/'launcher.log').open('w') as log:
    child=subprocess.Popen(command,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
    (job/'launch.json').write_text(json.dumps(dict(label=a.label,controller_pid=os.getpid(),runner_pid=child.pid,
        command=command,started_epoch=started,affinity=sorted(os.sched_getaffinity(0)),
        gem5_sha256=expected),indent=2)+'\n')
    rc=child.wait()
runs=list(set((ROOT/'build/tigon').glob('sim-*'))-before)
# Each cell is mounted under a separate workspace; exactly one run is expected.
if len(runs)!=1: raise RuntimeError('ambiguous run directories: %s'%runs)
run=runs[0]
subprocess.run(['python3','apps/tigon/classify_pc.py',str(run),'--binary','build/tigon/bench_ycsb.elf'],cwd=ROOT,check=False)
(job/'completion.json').write_text(json.dumps(dict(returncode=rc,run=str(run),ended_epoch=time.time(),
    wall_seconds=time.time()-started),indent=2)+'\n')
raise SystemExit(rc)
