#!/usr/bin/env python3
"""Audit completed SQL gates and derive server-only measured performance."""
import hashlib
import json
from pathlib import Path
import re

ROOT=Path(__file__).resolve().parents[1]
base=ROOT/'apps/phase3/transparent-evidence/o3-diagnose'
assert Path('/.dockerenv').exists()
results={}
for out in sorted(base.iterdir()):
    if not (out/'result.json').exists(): continue
    r=json.loads((out/'result.json').read_text())
    log=(out/'server.log').read_text(errors='replace')
    error=(out/'mysql.err').read_text(errors='replace') if (out/'mysql.err').exists() else ''
    denied=[x for x in log.splitlines() if ('P3-MANIFEST-DENY' in x or 'P3-ENOSYS' in x) and 'unknown syscall=439' not in x]
    ready=re.search(r'01:46:(\d+\.\d+).*ready for connections',error)
    stats=[]
    path=out/'server/stats.txt'
    if path.exists():
        for block in path.read_text().split('---------- Begin Simulation Statistics ----------')[1:]:
            d={k:float(v) for k,v in re.findall(r'^(simTicks|simInsts|hostSeconds)\s+([\d.]+)',block,re.M)}
            if d: stats.append(d)
    audit=dict(passed=r['passed'] and not denied and 'Shutdown complete' in error,
        ready_sim=float(ready[1])-40 if ready else None,
        ready_wall=r.get('ready_wall'),wall=r['wall'],device_ops=r['device_ops'],fsync=r['fsync'],
        guest=r.get('client_guest'),stats=stats,unexpected_denials=denied,
        binary_sha256=r['binary_sha256'])
    results[out.name]=audit

out=base/'formal32'
if (out/'result.json').exists():
    r=json.loads((out/'result.json').read_text())
    stats=results['formal32']['stats']
    text=(out/'server.log').read_text()
    dev=[(int(t),op) for op,t in re.findall(r'\[P3-DEVICE\].*? op=(\S+).*? complete=(\d+)',text)]
    windows=[]
    for before,after in zip(stats,stats[1:]):
        sim=(after['simTicks']-before['simTicks'])/1e12
        wall=after['hostSeconds']-before['hostSeconds']
        if sim<=0 or wall<=0: continue
        ops=[op for t,op in dev if before['simTicks']<t<=after['simTicks']]
        windows.append(dict(start_tick=before['simTicks'],end_tick=after['simTicks'],
            sim_seconds=sim,wall_seconds=wall,wall_per_sim_second=wall/sim,
            estimate_60s_hours=60*wall/sim/3600,device_ops=len(ops),fsync=ops.count('fsync'),
            instructions=after['simInsts']-before['simInsts']))
    results['formal32']['windows']=windows
    results['formal32']['stage_walls']={k:v for k,v in r.items() if k.endswith('_wall')}
for name in ['usr/sbin/mysqld','usr/bin/mysql']:
    path=ROOT/'apps/phase3/transparent/mysql-rootfs'/name
    results[name+'_sha256']=hashlib.sha256(path.read_bytes()).hexdigest()
(base/'summary.json').write_text(json.dumps(results,indent=2)+'\n')
print(json.dumps(results,indent=2))
