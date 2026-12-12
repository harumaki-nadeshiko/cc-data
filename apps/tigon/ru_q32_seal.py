"""Seal32GiB four-way campaign using terminal Docker evidence, not stale status."""
import hashlib
import http.client
import json
from pathlib import Path
import shutil
import socket

assert Path('/.dockerenv').exists()
root=Path('/campaign');base=root/'until-fail09-4way32g';d=json.loads((base/'complete.json').read_text())
class HTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.connect('/var/run/docker.sock')
def get(path):
    c=HTTP('localhost');c.request('GET','/v1.41'+path);r=c.getresponse();b=r.read();c.close();assert r.status==200;return json.loads(b)
def load(p):return json.loads(p.read_text()) if p.exists() else None
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
out=root/'until-fail09-4way32g-sealed';out.mkdir(exist_ok=False)
rows=[]
for row in d['rows']:
    r=dict(row);job=base/r['label'];run=root/r['run'];result=load(run/'result.json');info=get('/containers/'+r['container']+'/json')
    assert not info['State']['Running']
    r['docker_state']=info['State'];r['limits']={k:info['HostConfig'][k] for k in ('Memory','MemorySwap','CpusetCpus')}
    r['memory_cgroup_final']=load(job/'memory-cgroup.json')
    r['status']='OOM' if info['State']['OOMKilled'] else 'PRESSURE_GUARD_STOP' if (job/'stopped-for-first-fail.json').exists() else 'PASS' if result and result['passed'] else 'FAIL'
    if result:
        r['wall']=result['elapsed_seconds'];r['drain']=result['drain_metrics'];r['exits']=result['exits_before_cleanup']
        r['failed_checks']={n:[k for k,v in c.items() if not v] for n,c in result['checks'].items()}
    ticks=[x.get('end_tick',0) for x in r.get('drain',{}).values()]
    r['sim_seconds']=(max(ticks) if any(ticks) else r['tick'])/1e12
    r['same_as_18_17']='NO_FAILURE' if r['status']=='PASS' else 'NOT_ESTABLISHED_RESOURCE_OR_GUARD_CENSORED'
    for cap in r.get('captures',[]):cap['final_state']=get('/containers/'+cap['helper']+'/json')['State']
    dest=out/r['label'];dest.mkdir();(dest/'summary.json').write_text(json.dumps(r,indent=2)+'\n')
    for pattern in ('result.json','environment.json','launches.jsonl','*-pc.jsonl','*-live.json','node*/guest.log','node*/drain.json'):
        for p in run.glob(pattern):
            target=dest/'run'/p.relative_to(run);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,target)
    for p in job.glob('captures/*/*'):
        if p.is_file() and p.suffix in ('.txt','.json','.ep'):
            target=dest/'captures'/p.relative_to(job/'captures');target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,target)
    for pattern in ('memory-cgroup.json','stop*.json','stop*.txt','stopped*.json'):
        for p in job.glob(pattern):shutil.copy2(p,dest/p.name)
    rows.append(r)
samples=[json.loads(l) for l in (base/'pressure.jsonl').read_text().splitlines()]
pressure=dict(samples=len(samples),min_available_gib=min(s['available_bytes'] for s in samples)/(1<<30),
    max_some_avg10=max(s['psi']['some']['avg10'] for s in samples),max_full_avg10=max(s['psi']['full']['avg10'] for s in samples),trigger=d.get('host_pressure'))
summary=dict(reason=d['reason'],rows=rows,counts={s:sum(r['status']==s for r in rows) for s in ('PASS','OOM','FAIL','PRESSURE_GUARD_STOP')},host_pressure=pressure,
    budget_gib=142.5,remaining_not_launched=32-len(rows),service_scope='no gunicorn/lab-web interaction or oomd config modification; service survival not independently audited')
(base/'final-results.json').write_text(json.dumps(summary,indent=2)+'\n');(out/'final-results.json').write_text(json.dumps(summary,indent=2)+'\n')
lines=['# Candidate09 four-way32GiB campaign','',str(summary['counts']),'', '|Label|cpuset|status|commits0/1|wall(s)|sim(s)|peak cgroup GiB¹|','|---|---|---|---|---:|---:|---:|']
for r in rows:
    c=r['commits'];raw=r['memory_cgroup_final'] or {};peak=int(raw.get('memory.peak',0))/(1<<30)
    lines.append('|%s|%s|%s|%s/%s|%.3f|%.9f|%.2f|'%(r['label'],r['cpuset'],r['status'],c.get('node0'),c.get('node1'),r['wall'],r['sim_seconds'],peak))
lines+=['','¹Last saved cgroup memory.peak, may precede terminal exit.', '', 'Pressure evidence: '+json.dumps(pressure),
        '', 'No non-OOM protocol failure confirmed; stopped at pressure guard, no further batch.']
(base/'results.md').write_text('\n'.join(lines)+'\n');(out/'results.md').write_text('\n'.join(lines)+'\n')
for name in ('status.json','complete.json','progress.jsonl','pressure.jsonl','host-pressure.json','pressure-guard.json','stop-plan.json','cgroup-events.jsonl'):
    p=base/name
    if p.exists():shutil.copy2(p,out/name)
shutil.copytree(base/'capture-analysis',out/'capture-analysis')
manifest={str(p.relative_to(out)):sha(p) for p in out.rglob('*') if p.is_file()}
(out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print('\n'.join(lines));print('sealed',len(manifest),'files')
