#!/usr/bin/env python3
"""Capture PCs, retired instructions and resource deltas, not tick-only progress."""
import gzip
import json
from pathlib import Path
import re
import sys
assert Path('/.dockerenv').exists()
d=Path(sys.argv[1]);report={}
for n in range(2):
    path=d/f'gem5{n}.log.gz';threads=[];lastdev=None;dev=fsync=expanded=0;lastsummary=[];sample=''
    try:
        for line in gzip.open(path,'rt',errors='replace'):
            if '[P3-THREAD-SAMPLE]' in line:threads=[];sample=line.strip()
            if '[P3-THREAD]' in line and ' status=3 ' not in line:threads.append(line.strip())
            if '[P3-DEVICE]' in line:dev+=1;lastdev=line.strip();fsync+=' op=fsync ' in line
            if 'accesses=' in line:expanded+=1
            if '[ORDER-FENCE-SUMMARY]' in line:lastsummary=(lastsummary+[line.strip()])[-2:]
    except EOFError:pass
    stats=d/f'node{n}/stats.txt'
    commits={}
    if stats.exists():
        with stats.open('rb') as stream:
            stream.seek(0,2)
            stream.seek(max(0,stream.tell()-(64<<20)))
            stats_tail=stream.read().decode(errors='replace')
        for cpu,value in re.findall(r'^system.cpu(\d+)\.commitStats0.numInsts\s+(\d+)',stats_tail,re.M):
            if int(value):commits[cpu]=int(value)
    report[str(n)]=dict(device=dev,fsync=fsync,lastdevice=lastdev,expanded=expanded,sample=sample,
                        threads=threads,commits=commits,last_fences=lastsummary)
resource=d/'resources.jsonl'
if resource.exists():
    samples=[json.loads(x) for x in resource.read_text().splitlines()]
    if len(samples)>1:
        a,b=samples[-2:];seconds=b['wall']-a['wall']
        report['resources']=dict(wall=b['wall'],seconds=seconds,processes={})
        for name,values in b['processes'].items():
            old=a['processes'].get(name,values)
            report['resources']['processes'][name]=dict(cpu_seconds=(values['user_ticks']+values['system_ticks']-old['user_ticks']-old['system_ticks'])/100,
                rss_mib=values['rss_pages']/256,cpu=values['cpu'])
(d/'progress.json').write_text(json.dumps(report,indent=2)+'\n')
print(json.dumps(report,indent=2))
