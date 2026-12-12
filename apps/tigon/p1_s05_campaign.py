"""Frozen s05 P1 orchestration and receipt verification, Docker only."""
from pathlib import Path
import hashlib,http.client,json,os,shutil,socket,time
assert Path('/.dockerenv').exists()
BASE=Path('/campaign');HOST=os.environ['RU_HOST_ROOT']
OUT=BASE/'p1-s05-campaign-20261124';OUT.mkdir(exist_ok=False)
class UnixHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.connect('/var/run/docker.sock')
def api(method,path,body=None):
    c=UnixHTTP('localhost');c.request(method,'/v1.41'+path,json.dumps(body) if body is not None else None,{'Content-Type':'application/json'})
    r=c.getresponse();data=r.read();c.close()
    if r.status>=300:raise RuntimeError((r.status,path,data.decode()))
    try:return json.loads(data)
    except ValueError:return data.decode(errors='replace')
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for x in iter(lambda:f.read(1<<20),b''):h.update(x)
    return h.hexdigest()
def save(p,d):
    t=p.with_suffix('.tmp');t.write_text(json.dumps(d,indent=2)+'\n');t.replace(p)
def pressure():
    proc=Path('/hostproc');fields={l.split(':')[0]:l.split(':')[1].strip() for l in (proc/'meminfo').read_text().splitlines()}
    psi={}
    for l in (proc/'pressure/memory').read_text().splitlines():
        parts=l.split();psi[parts[0]]={k:float(v) for k,v in (s.split('=') for s in parts[1:])}
    return dict(wall=time.time(),available_bytes=int(fields['MemAvailable'].split()[0])*1024,psi=psi)
before=pressure();save(OUT/'pressure-before.json',before)
assert before['available_bytes']>(6*64+210)*(1<<30)
assert before['psi']['some']['avg10']<1 and before['psi']['full']['avg10']<.1
SOURCE=BASE/'a-snapshot-reg32-s05'
CAND=BASE/'a-snapshot-20261124-s05'
EXPECTED={'ubio':'1e48c31951d39542e8b9bf2e3564cecc31e36651095e7dc4703f64f7f57fbdfd','gem5.fast':'9053d0369527214bf762e20f36ec677462ee8817af44b8d6b837f2649757ea07'}
assert {k:sha(CAND/k) for k in EXPECTED}==EXPECTED
cases=[('tpcc',2,2,32,0),('tpcc',2,2,32,1),('ycsb',2,1,32,1),('ycsb',8,1,32,1),('ycsb',2,1,64,0),('ycsb',2,1,64,1)]
rows=[]
for i,(w,n,s,t,c) in enumerate(cases):
    label=f'p1s05-{w}-{n}n{s}s-{t}-on{c}';job=OUT/label;job.mkdir()
    for name in ('apps','configs','gem5'):shutil.copytree(SOURCE/name,job/name,copy_function=os.link)
    (job/'build/tigon').mkdir(parents=True)
    shutil.copytree(SOURCE/'build/bin',job/'build/bin',copy_function=os.link)
    shutil.copytree(CAND,job/'build/tigon/candidate',copy_function=os.link)
    guest=BASE/'barrier-tpcc-v2.elf' if w=='tpcc' else SOURCE/'build/tigon/bench_ycsb.elf'
    guest_sha=sha(guest)
    assert guest_sha==('52b2b91e24d99847ed39cad5ff3c025c36a458f6f589b259490739fa86611e9b' if w=='tpcc' else '3dc7285e5c9553c4451a33b319bdb1c5b1aa39e036330ec66f5bffcff9812933')
    shutil.copy2(guest,job/'build/tigon'/f'bench_{w}.elf')
    cpuset=f'{i*16}-{i*16+15}'
    cmd=['python3','apps/tigon/run_sim.py','--nodes',str(n),'--sockets',str(s),'--workload',w,'--transactions',str(t),'--ru-combine',str(c),'--ycsb-cross-ratio','100','--phase-markers','--drain','--timeout','43200','--file-limit-mib','32','--run-limit-mib','512','--reserve-mib','2048','--gem5','build/tigon/candidate/gem5.fast','--ubio','build/tigon/candidate/ubio','--binary',f'build/tigon/bench_{w}.elf']
    name='p6-'+label
    config=dict(Image='ubcc-dev:ubuntu20.04',User='0:0',WorkingDir='/work',Cmd=cmd,Env=['P6_ACCEPTANCE_SCOPE=business_barrier'],HostConfig=dict(Binds=[f'{HOST}/{OUT.name}/{label}:/work'],Memory=64*(1<<30),MemorySwap=64*(1<<30),CpusetCpus=cpuset,CapAdd=['SYS_PTRACE'],SecurityOpt=['seccomp=unconfined']))
    api('POST','/containers/create?name='+name,config);api('POST','/containers/'+name+'/start')
    row=dict(label=label,container=name,workload=w,nodes=n,sockets=s,transactions=t,combine=c,cpuset=cpuset,cap_gib=64,candidate=CAND.name,sha256=dict(EXPECTED,guest=guest_sha),runner_sha=sha(job/'apps/tigon/run_sim.py'),sim_config_sha=sha(job/'apps/tigon/sim_config.py'),started=time.time(),command=cmd,status='RUNNING')
    rows.append(row);save(job/'launch-receipt.json',row)
save(OUT/'status.json',rows)
# Natural completion only: failure in one case never terminates another.
while any(r['status']=='RUNNING' for r in rows):
    p=pressure()
    with (OUT/'pressure.jsonl').open('a') as f:f.write(json.dumps(p)+'\n')
    for row in rows:
        if row['status']!='RUNNING':continue
        job=OUT/row['label'];state=api('GET','/containers/'+row['container']+'/json')['State']
        runs=list(job.glob('build/tigon/sim-*'))
        if runs:
            run=runs[0];row['run']=str(run.relative_to(BASE))
            result=run/'result.json'
            if result.exists():
                d=json.loads(result.read_text());row.update(status=d.get('status','FAIL'),wall=d['elapsed_seconds'],barrier=d.get('barrier_nodes'),shutdown=d.get('post_barrier_status'),oom_gate=d.get('oom_gate_passed'),failures=d.get('pre_barrier_failures'),exits=d['exits_before_cleanup'],drain=d['drain_metrics'])
                if state.get('OOMKilled'):row['status']='FAIL_OOM'
        if not state['Running'] and row['status']=='RUNNING':row.update(status='FAIL_MISSING_RESULT',state=state)
    save(OUT/'status.json',rows)
    print([(r['label'],r['status'],r.get('wall')) for r in rows],flush=True)
    if any(r['status']=='RUNNING' for r in rows):time.sleep(180)
save(OUT/'pressure-after.json',pressure());save(OUT/'complete.json',rows)
