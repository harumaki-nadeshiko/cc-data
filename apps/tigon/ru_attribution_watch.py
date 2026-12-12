"""Account for task helpers separately and refresh trajectory summaries."""
import http.client
import json
from pathlib import Path
import socket
import subprocess
import time
assert Path('/.dockerenv').exists()
root=Path('/campaign/until-fail09-4way48g-attribution')
class HTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.connect('/var/run/docker.sock')
def get(path):
    c=HTTP('localhost',timeout=5);c.request('GET','/v1.41'+path);r=c.getresponse();data=r.read();c.close()
    return json.loads(data) if r.status==200 else None
while not root.exists():time.sleep(1)
count=0
while True:
    begin=time.monotonic();helpers=[]
    for c in get('/containers/json') or []:
        names=c['Names']
        if not any(n.startswith('/p6-cap-ua09') or n in ('/p6-ru-attribution-controller','/p6-ru-attribution-watcher','/p6-ru-offline-analysis') for n in names):continue
        stats=get('/containers/'+c['Id']+'/stats?stream=false')
        if stats:helpers.append(dict(names=names,memory=stats.get('memory_stats',{})))
    with (root/'helpers-memory.jsonl').open('a') as f:f.write(json.dumps(dict(timestamp=time.time(),helpers=helpers))+'\n')
    count+=1
    if count%4==0 or (root/'complete.json').exists():
        subprocess.run(['python3','/campaign/ru_attribution_summary.py',str(root)],check=True)
    if (root/'complete.json').exists():break
    time.sleep(max(1,15-(time.monotonic()-begin)))
