"""Seal the capped campaign, keeping OOM separate from protocol failure."""
import hashlib
import http.client
import json
from pathlib import Path
import re
import shutil
import socket

assert Path('/.dockerenv').exists()
root=Path('/campaign');base=root/'until-fail09-memory-v2'
class HTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.connect('/var/run/docker.sock')
def get(path):
    c=HTTP('localhost');c.request('GET','/v1.41'+path);r=c.getresponse();b=r.read();c.close()
    if r.status>=300:raise RuntimeError((r.status,path,b))
    return json.loads(b)
def load(p):return json.loads(p.read_text()) if p.exists() else None
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
complete=load(base/'complete.json');assert complete and len(complete['rows'])==32
out=root/'until-fail09-memory-v2-sealed';out.mkdir(exist_ok=False)
rows=[]
for row in complete['rows']:
    row=dict(row);job=base/row['label'];run=root/row['run'];receipt=load(run/'result.json')
    info=get('/containers/'+row['container']+'/json')
    row['docker_state']=info['State'];row['memory_limit']=info['HostConfig']['Memory'];row['memory_swap']=info['HostConfig']['MemorySwap']
    assert row['memory_limit']==6*(1<<30) and row['memory_swap']==row['memory_limit']
    row['oom_confirmed']=info['State']['OOMKilled'];assert row['oom_confirmed']
    row['classification']='RESOURCE_OOM_NOT_PROTOCOL';row['same_as_18_17']='NOT_ESTABLISHED_RESOURCE_CENSORED'
    row['receipt_present']=receipt is not None
    if receipt:
        row['exits']=receipt['exits_before_cleanup'];row['drain']=receipt['drain_metrics'];row['wall']=receipt['elapsed_seconds']
        row['failed_checks']={n:[k for k,v in c.items() if not v] for n,c in receipt['checks'].items()}
    latest_state=0;recov={};metrics={}
    for p in run.glob('*-live.json'):
        d=load(p)
        if d:
            recov[p.name]=dict(recovery=d['recovery'],blocked=d['blocked'])
            for s in d['state'].values():
                for t in re.findall(r'\btick=(\d+)',s):latest_state=max(latest_state,int(t))
    row['last_state_tick']=latest_state;row['sim_seconds']=row['tick']/1e12;row['recovery_counts']=recov
    for p in run.glob('node*/guest.log'):
        text=p.read_text();rings=re.findall(r'P6 RING_FINAL.*',text);wal=run/('wal'+p.parent.name[4:]+'_group_commit.txt')
        metrics[p.parent.name]=dict(ring=rings[-1:] or None,wal_bytes=wal.stat().st_size if wal.exists() else 0,
            drain=load(p.parent/'drain.json'),guest_tail=text[-1200:])
    row['node_metrics']=metrics
    for cap in row.get('captures',[]):
        helper=get('/containers/'+cap['helper']+'/json')
        cap['final_state']=helper['State'];cap['memory_limit']=helper['HostConfig']['Memory']
        assert cap['memory_limit']==2*(1<<30)
    row['memory_peak_scope']='periodic cgroup usage, not continuous peak'
    dest=out/row['label'];dest.mkdir()
    (dest/'summary.json').write_text(json.dumps(row,indent=2)+'\n')
    for pattern in ('result.json','environment.json','launches.jsonl','*-pc.jsonl','*-live.json','node*/guest.log','node*/drain.json','processes-before.txt','processes-after.txt'):
        for p in run.glob(pattern):
            target=dest/'run'/p.relative_to(run);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,target)
    for p in job.glob('captures/*/*'):
        if p.is_file() and p.suffix in ('.json','.txt','.ep'):
            target=dest/'captures'/p.relative_to(job/'captures');target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,target)
    rows.append(row)
batches=[]
for batch in range(4):
    selected=rows[batch*8:(batch+1)*8]
    batches.append(dict(batch=batch+1,PASS=sum(r['status']=='PASS' for r in selected),OOM=sum(r['oom_confirmed'] for r in selected),non_OOM_FAIL=0))
summary=dict(outcome='32_ATTEMPTS_ALL_RESOURCE_OOM',batches=batches,rows=rows,
    limits=dict(run_gib=6,sampler_gib=2,max_samplers=2,controller_gib=1,offline_gib=2,watcher_gib=0.5,total_gib=55.5),
    blocker='same frozen candidate09 2-node run reaches 6GiB cgroup memory.max before 64tx completion',
    protocol_failure=False,same_as_18_17=False)
(base/'resource-results.json').write_text(json.dumps(summary,indent=2)+'\n')
(out/'resource-results.json').write_text(json.dumps(summary,indent=2)+'\n')
lines=['# Candidate09 8-way bounded-memory campaign','', '**0 PASS / 0 non-OOM FAIL / 32 OOM**', '',
       '|Label|cpuset|wall(s)|sim(s), last thread sample|commits node0/1|result|same as18/17|',
       '|---|---|---:|---:|---|---|---|']
for r in rows:
    cs=r['commits'];lines.append('|%s|%s|%.3f|%.9f|%s/%s|OOM|not established|'%(r['label'],r['cpuset'],r['wall'],r['sim_seconds'],cs.get('node0'),cs.get('node1')))
lines+=['','All OOMs confirmed by Docker State.OOMKilled; no protocol failure inferred.',
        'All runs retain phase=run_begin with no final drain; raw captures/cores remain under campaign run directories.',
        'Candidate/guest SHA per run retained in resource-results.json. Original18/17 receipt unchanged.']
(out/'results.md').write_text('\n'.join(lines)+'\n');(base/'results.md').write_text('\n'.join(lines)+'\n')
for name in ('status.json','complete.json','progress.jsonl'):
    shutil.copy2(base/name,out/name)
manifest={str(p.relative_to(out)):sha(p) for p in out.rglob('*') if p.is_file()}
(out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print('\n'.join(lines));print('BATCHES',batches)
