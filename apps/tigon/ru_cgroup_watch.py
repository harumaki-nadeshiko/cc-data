"""Bounded read-only pressure/cgroup watcher; never accesses service cgroups."""
import http.client
import json
from pathlib import Path
import socket
import time
assert Path('/.dockerenv').exists()
class HTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.connect('/var/run/docker.sock')
def api(method,path,data=None):
    c=HTTP('localhost');c.request(method,'/v1.41'+path,json.dumps(data) if data else None,{'Content-Type':'application/json'});r=c.getresponse();b=r.read();c.close()
    if r.status>=300:return None
    try:return json.loads(b)
    except ValueError:return b
root=Path('/campaign/until-fail09-4way32g')
for _ in range(8*43200//30):
    rows=[];status=json.loads((root/'status.json').read_text())
    for run in status['rows']:
        name=run['container'];info=api('GET',f'/containers/{name}/json')
        if not info or not info['State']['Running']:continue
        code='from pathlib import Path;import json,time;p=Path("/sys/fs/cgroup");d={n:(p/n).read_text() for n in ("memory.events","memory.current","memory.peak","memory.pressure") if (p/n).exists()};d["timestamp"]=time.time();q=Path("memory-cgroup.tmp");q.write_text(json.dumps(d));q.replace("memory-cgroup.json")'
        e=api('POST',f'/containers/{name}/exec',dict(Cmd=['python3','-c',code],AttachStdout=False,AttachStderr=False))
        if e:api('POST',f'/exec/{e["Id"]}/start',dict(Detach=True,Tty=False))
        p=root/run['label']/'memory-cgroup.json'
        if p.exists():rows.append(dict(label=run['label'],data=json.loads(p.read_text())))
    with (root/'cgroup-events.jsonl').open('a') as f:f.write(json.dumps(dict(timestamp=time.time(),rows=rows))+'\n')
    if (root/'complete.json').exists():break
    time.sleep(30)
