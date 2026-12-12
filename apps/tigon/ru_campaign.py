"""One isolated RU regression. Invocation must run in ubcc-dev Docker."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time

assert Path('/.dockerenv').exists(), 'Docker required'
root=Path(__file__).resolve().parents[2]
p=argparse.ArgumentParser();p.add_argument('--label',required=True)
p.add_argument('--nodes',type=int,default=2);p.add_argument('--sockets',type=int,default=1)
p.add_argument('--transactions',type=int,default=64);p.add_argument('--combine',choices=('0','1'),required=True)
p.add_argument('--candidate',default='stage1-candidate-05')
p.add_argument('--workload',choices=('ycsb','tpcc'),default='ycsb')
p.add_argument('--binary',default=None,help='guest ELF override; default run_sim workload binary')
p.add_argument('--timeout',type=int,default=43200)
p.add_argument('--cross-ratio',type=int,default=100)
p.add_argument('--tpcc-neworder-dist',type=int,default=10)
p.add_argument('--tpcc-payment-dist',type=int,default=15)
a=p.parse_args()
job=root/'campaign'/a.label;job.mkdir(parents=True,exist_ok=False)
candidate='build/tigon/existing-sharer-ru-20261113/'+a.candidate
cmd=['python3','apps/tigon/run_sim.py','--nodes',str(a.nodes),'--sockets',str(a.sockets),
     '--workload',a.workload,'--transactions',str(a.transactions),
     '--ru-combine',a.combine,'--phase-markers','--drain','--timeout',str(a.timeout),
     '--file-limit-mib','32','--run-limit-mib','512','--reserve-mib','2048',
     '--gem5',candidate+'/gem5.fast','--ubio',candidate+'/ubio']
if a.workload=='ycsb':
    cmd += ['--ycsb-cross-ratio',str(a.cross_ratio)]
else:
    cmd += ['--tpcc-neworder-dist',str(a.tpcc_neworder_dist),
            '--tpcc-payment-dist',str(a.tpcc_payment_dist)]
if a.binary:
    cmd += ['--binary',a.binary]
with (job/'launcher.log').open('w') as log:
    proc=subprocess.Popen(cmd,cwd=root,stdout=log,stderr=subprocess.STDOUT)
    (job/'launch.json').write_text(json.dumps(dict(pid=proc.pid,started=time.time(),
        affinity=sorted(os.sched_getaffinity(0)),command=cmd),indent=2)+'\n')
    rc=proc.wait()
(job/'exit.json').write_text(json.dumps(dict(returncode=rc,ended=time.time()))+'\n')
raise SystemExit(rc)
