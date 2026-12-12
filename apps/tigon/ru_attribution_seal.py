"""Seal raw trajectories and terminal receipts with verified cap/OOM metadata."""
import hashlib
import http.client
import json
from pathlib import Path
import shutil
import socket

assert Path('/.dockerenv').exists()
root=Path('/campaign');base=root/'until-fail09-4way48g-attribution'
class HTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.connect('/var/run/docker.sock')
def get(path):
    c=HTTP('localhost');c.request('GET','/v1.41'+path);r=c.getresponse();b=r.read();c.close();assert r.status==200;return json.loads(b)
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
summary=json.loads((base/'attribution-summary.json').read_text());state=json.loads((base/'complete.json').read_text())
rows=[]
for r in state['rows']:
    r=dict(r);info=get('/containers/'+r['container']+'/json');r['docker_state']=info['State'];r['docker_limits']={k:info['HostConfig'][k] for k in ('Memory','MemorySwap','CpusetCpus')}
    assert info['HostConfig']['Memory']==48*2**30 and not info['State']['Running']
    for cap in r.get('captures',[]):cap['final_state']=get('/containers/'+cap['helper']+'/json')['State']
    rows.append(r)
pressure=[json.loads(l) for l in (base/'pressure.jsonl').read_text().splitlines()]
summary['terminal_rows']=rows
summary['pressure_summary']=dict(samples=len(pressure),min_available_gib=min(s['available_bytes'] for s in pressure)/2**30,
    max_some_avg10=max(s['psi']['some']['avg10'] for s in pressure),max_full_avg10=max(s['psi']['full']['avg10'] for s in pressure))
helper_peaks={}
for line in (base/'helpers-memory.jsonl').open():
    for h in json.loads(line)['helpers']:
        for n in h['names']:helper_peaks[n]=max(helper_peaks.get(n,0),h['memory'].get('usage',0))
summary['helper_usage_peaks_bytes']=helper_peaks
(base/'final-attribution.json').write_text(json.dumps(summary,indent=2)+'\n')
out=root/'until-fail09-4way48g-attribution-sealed';out.mkdir(exist_ok=False)
for name in ('status.json','complete.json','pressure.jsonl','host-pressure.json','helpers-memory.jsonl','attribution-summary.json','final-attribution.json'):
    shutil.copy2(base/name,out/name)
for r in rows:
    job=base/r['label'];dest=out/r['label'];dest.mkdir();shutil.copytree(job/'attribution',dest/'attribution')
    run=root/r['run']
    for pattern in ('result.json','environment.json','launches.jsonl','*-pc.jsonl','*-live.json','node*/guest.log','node*/drain.json'):
        for p in run.glob(pattern):
            target=dest/'run'/p.relative_to(run);target.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,target)
    (dest/'summary.json').write_text(json.dumps(r,indent=2)+'\n')
manifest={str(p.relative_to(out)):sha(p) for p in out.rglob('*') if p.is_file()}
(out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print('sealed',len(manifest),'files',out)
print('pressure',summary['pressure_summary']);print('helper_peaks',helper_peaks)
