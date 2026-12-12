#!/usr/bin/env python3
"""Server-clock performance windows with contemporaneous storage evidence."""
import argparse
import json
import os
from pathlib import Path
import re
import signal
import time

assert Path('/.dockerenv').exists()
p=argparse.ArgumentParser()
p.add_argument('directory')
p.add_argument('--seconds',type=int,default=60)
p.add_argument('--samples',type=int,default=3)
a=p.parse_args()
out=Path(a.directory)
pid=int((out/'server.pid').read_text())
with (out/'performance-windows.jsonl').open('a') as f:
    for i in range(a.samples):
        os.kill(pid,signal.SIGUSR1)
        time.sleep(.5)
        text=(out/'server/stats.txt').read_text()
        block=text.split('---------- Begin Simulation Statistics ----------')[-1]
        stats={k:float(v) for k,v in re.findall(r'^(simTicks|simInsts|hostSeconds)\s+([\d.]+)',block,re.M)}
        logs=(out/'server.log').read_text()
        dev=re.findall(r'^\[P3-DEVICE\].*',logs,re.M)
        record=dict(epoch=time.time(),stats=stats,device_ops=len(dev),
            fsync=sum(' op=fsync ' in x for x in dev),last_device=dev[-1:] or None)
        f.write(json.dumps(record)+'\n');f.flush()
        print(json.dumps(record),flush=True)
        if i+1<a.samples: time.sleep(a.seconds)
