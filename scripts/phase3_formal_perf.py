#!/usr/bin/env python3
"""Attach perf only after server ready and SQL phase begins, inside Docker."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import time

assert Path('/.dockerenv').exists()
p=argparse.ArgumentParser()
p.add_argument('directory')
p.add_argument('--seconds',type=int,default=120)
a=p.parse_args()
out=Path(a.directory)
deadline=time.monotonic()+8000
while time.monotonic()<deadline:
    stages=out/'stages.json'
    if stages.exists() and 'sql_start_wall' in json.loads(stages.read_text()):
        break
    if (out/'result.json').exists():
        raise SystemExit('Run ended before SQL phase')
    time.sleep(1)
else:
    raise SystemExit('SQL phase deadline')
pid=int((out/'server.pid').read_text())
env=dict(os.environ,LD_LIBRARY_PATH='/hostlib')
started=time.time()
os.kill(pid,signal.SIGUSR1)
with (out/'formal-perf-record.log').open('w') as log:
    result=subprocess.run(['/usr/bin/perf_real','record','-e','cycles:u','-F','199',
        '-p',str(pid),'-o',str(out/'formal-perf.data'),'--','/usr/bin/env',
        '-u','LD_LIBRARY_PATH','sleep',str(a.seconds)],env=env,stdout=log,stderr=log)
with (out/'formal-perf.txt').open('w') as log:
    subprocess.run(['/usr/bin/perf_real','report','--stdio','--no-children',
        '-i',str(out/'formal-perf.data')],env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
(out/'formal-perf-window.json').write_text(json.dumps(dict(start_epoch=started,
    end_epoch=time.time(),seconds=a.seconds,pid=pid,returncode=result.returncode),indent=2))
