"""Docker API orchestrator: frozen 09, eight independent replicas per batch."""
import collections
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import shutil
import socket
import time

assert Path('/.dockerenv').exists()
BASE=Path('/campaign');HOST=os.environ['RU_HOST_ROOT']
CAMPAIGN=os.environ.get('RU_CAMPAIGN','until-fail09-memory-v2')
PREFIX=os.environ.get('RU_LABEL_PREFIX','uf09m2')
OUT=BASE/CAMPAIGN;OUT.mkdir(exist_ok=False)
GIB=1<<30
PARALLEL=int(os.environ.get('RU_PARALLEL','4'))
RUN_MEMORY=int(os.environ.get('RU_RUN_GIB','32'))*GIB
CAPTURE_MEMORY=int(os.environ.get('RU_CAPTURE_GIB','4'))*GIB
MAX_CAPTURES=2
# Sum of configured caps: four32GiB runs, two4GiB captures, controller2GiB,
# offline4GiB and watcher512MiB. No service/cgroup configuration is changed.
TOTAL_BUDGET=PARALLEL*RUN_MEMORY+MAX_CAPTURES*CAPTURE_MEMORY+int(6.5*GIB)
assert TOTAL_BUDGET<=int(os.environ.get('RU_TOTAL_GIB','160'))*GIB and 1<=PARALLEL<=4
MAX_RUNS=int(os.environ.get('RU_MAX_RUNS','32'))
ATTRIBUTION=os.environ.get('RU_ATTRIBUTION')=='1'
class UnixHTTP(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.connect('/var/run/docker.sock')
def api(method,path,body=None):
    c=UnixHTTP('localhost');data=json.dumps(body).encode() if body is not None else None
    c.request(method,'/v1.41'+path,data,{'Content-Type':'application/json'});r=c.getresponse();b=r.read();c.close()
    if r.status>=300:raise RuntimeError((r.status,path,b.decode()))
    try:return json.loads(b)
    except ValueError:return b.decode(errors='replace')
def atomic(path,data):
    t=path.with_suffix('.tmp');t.write_text(json.dumps(data,indent=2)+'\n');t.replace(path)
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
EXPECTED={'gem5.fast':'17e06989cc86b7f3d964d96a69629f4386588e523f849fe5eb078da0495cd253',
          'ubio':'4f2fc05fad59395ae3124f5c70d8c9c0da52d832ce9907f16150b22f05bdba2c'}
CANDIDATE=os.environ.get('RU_CANDIDATE','stage3-candidate-09')
GUEST_SHA=os.environ.get('RU_GUEST_SHA','4bfa44e8b3e635b7ff6451cccc3c1960d0f95e28f52baea9146bcc7384314b0c')
INPUTS=os.environ.get('RU_INPUTS','matrix09-inputs')
if CANDIDATE!='stage3-candidate-09':
    # New candidates must have their own immutable expected hash receipt.
    EXPECTED=json.loads((BASE/os.environ['RU_EXPECTED_JSON']).read_text())
    assert set(EXPECTED)=={'gem5.fast','ubio'}
rows=[];capture_history={}
controller=api('GET','/containers/'+os.environ['HOSTNAME']+'/json')
if not 0<controller['HostConfig'].get('Memory',0)<=2*GIB:
    raise RuntimeError('controller requires --memory=2g --memory-swap=2g before launch')
def pressure():
    proc=Path('/hostproc') if Path('/hostproc/meminfo').exists() else Path('/proc')
    available=int(re.search(r'MemAvailable:\s+(\d+)',(proc/'meminfo').read_text())[1])*1024
    psi={}
    for line in (proc/'pressure/memory').read_text().splitlines():
        parts=line.split();psi[parts[0]]={k:float(v) for k,v in (s.split('=') for s in parts[1:])}
    high=psi.get('some',{}).get('avg10',0)>=1.0 or psi.get('full',{}).get('avg10',0)>=0.1
    return dict(timestamp=time.time(),available_bytes=available,psi=psi,pressure_high=high,
        launch_allowed=available>=200*GIB+TOTAL_BUDGET and not high,
        reserve_breached=available<200*GIB)
def memory_admission():
    return pressure()['launch_allowed']
def launch(index):
    if not memory_admission():raise RuntimeError('memory admission blocked: batch budget plus200GiB host reserve / PSI guard')
    label=f'{PREFIX}-b{(index-1)//PARALLEL+1:02d}-r{index:02d}-64off';name='p6-'+label;job=OUT/label
    shutil.copytree(BASE/INPUTS,job,copy_function=os.link)
    if ATTRIBUTION:
        for script in ('ru_memory_attribution.py','ru_attribution_run.py'):
            shutil.copy2(BASE/script,job/'apps/tigon'/script)
    candidate=job/'build/tigon/existing-sharer-ru-20261113'/CANDIDATE
    hashes={n:sha(candidate/n) for n in EXPECTED};assert hashes==EXPECTED
    hashes['guest']=sha(job/'build/tigon/bench_ycsb.elf');assert hashes['guest']==GUEST_SHA
    slot=(index-1)%PARALLEL;cpuset=f'{slot*16}-{slot*16+15}'
    config=dict(Image='ubcc-dev:ubuntu20.04',User='0:0',WorkingDir='/work',
        Cmd=['python3','apps/tigon/'+('ru_attribution_run.py' if ATTRIBUTION else 'ru_campaign.py'),'--label',label,'--combine','0','--candidate',CANDIDATE,'--transactions','64'],
        HostConfig=dict(Binds=[f'{HOST}/{CAMPAIGN}/{label}:/work'],CpusetCpus=cpuset,
            Memory=RUN_MEMORY,MemorySwap=RUN_MEMORY,PidsLimit=256,OomScoreAdj=500,
            CapAdd=['SYS_PTRACE'],SecurityOpt=['seccomp=unconfined']))
    api('POST','/containers/create?name='+name,config);api('POST','/containers/'+name+'/start')
    row=dict(label=label,container=name,cpuset=cpuset,index=index,started=time.time(),sha256=hashes,status='STARTED',
        memory_limit=RUN_MEMORY,campaign_budget=TOTAL_BUDGET)
    rows.append(row);atomic(job/'campaign-launch.json',row);return row
def exec_in(name,cmd):
    if not api('GET','/containers/'+name+'/json')['State']['Running']:return None
    e=api('POST',f'/containers/{name}/exec',dict(Cmd=cmd,AttachStdout=True,AttachStderr=True))['Id']
    try:api('POST',f'/exec/{e}/start',dict(Detach=True,Tty=False))
    except RuntimeError:
        if not api('GET','/containers/'+name+'/json')['State']['Running']:return None
        raise
    for _ in range(120):
        state=api('GET',f'/exec/{e}/json')
        if not state['Running']:return state['ExitCode']
        time.sleep(1)
    return None
def capture(row,reason):
    active=api('GET','/containers/json')
    helpers=[c for c in active if any(n.startswith('/p6-cap-') for n in c.get('Names',[]))]
    if len(helpers)>=MAX_CAPTURES or not memory_admission():
        row['capture_deferred']=dict(reason='MEMORY_OR_CAPTURE_CONCURRENCY_LIMIT',wall=time.time(),active=len(helpers))
        return
    job=OUT/row['label'];stamp=str(int(time.time()));dest=job/'captures'/stamp;dest.mkdir(parents=True)
    state=api('GET','/containers/'+row['container']+'/json')
    # Exact namespace and host PID inventory is retained before any attach.
    top=api('GET','/containers/'+row['container']+'/top?ps_args=-eo%20pid,args')
    atomic(dest/'processes.json',dict(container_state=state['State'],top=top,reason=reason,row=row))
    run=next((job/'build/tigon').glob('sim-*'),None)
    if run:
        for p in run.glob('*-pc.jsonl'):shutil.copy2(p,dest/p.name)
        for p in run.glob('*-live.json'):shutil.copy2(p,dest/p.name)
        for p in run.glob('node*/guest.log'):
            t=dest/p.parent.name;t.mkdir(exist_ok=True);shutil.copy2(p,t/p.name)
    # Read-only gdb helpers attach to exact PIDs obtained from launches.jsonl.
    launches=[json.loads(l) for l in (run/'launches.jsonl').read_text().splitlines()] if run else []
    helper='p6-cap-'+PREFIX+'-'+stamp+'-'+str(row['index'])
    cmds=[]
    for child in launches:
        if child['name'].startswith(('gem5-','ubio-')):
            script='ru_frozen_guest.gdb' if child['name'].startswith('gem5-') else 'ru_home_audit.gdb'
            output=f"/campaign/{CAMPAIGN}/{row['label']}/captures/{stamp}/{child['name']}.gdb.txt"
            cmds.append(f"RU_AUDIT_PID={child['pid']} RU_CAPTURE_PREFIX={output[:-8]} gdb -q -batch -x /campaign/{script} > {output} 2>&1")
            if child['name'].startswith('gem5-'):
                cmds.append(f"RU_AUDIT_PID={child['pid']} gdb -q -batch -x /campaign/ru_ep_audit.gdb > {output}.ep 2>&1")
    for child in launches:
        if child['name'] in ('ubio-0','ubio-1','network'):
            output=f"/campaign/{CAMPAIGN}/{row['label']}/captures/{stamp}/{child['name']}.bt.txt"
            cmds.append(f"gdb -q -batch -p {child['pid']} -ex 'set pagination off' -ex 'thread apply all bt 16' -ex detach > {output} 2>&1")
    if cmds:
        config=dict(Image='ubcc-dev:ubuntu20.04',User='0:0',WorkingDir='/campaign',Cmd=['bash','-lc','; '.join(cmds)],
            HostConfig=dict(Binds=[f'{HOST}:/campaign'],PidMode='container:'+row['container'],
                Memory=CAPTURE_MEMORY,MemorySwap=CAPTURE_MEMORY,NanoCpus=1000000000,PidsLimit=64,OomScoreAdj=750,
                CapAdd=['SYS_PTRACE'],SecurityOpt=['seccomp=unconfined']))
        api('POST','/containers/create?name='+helper,config);api('POST','/containers/'+helper+'/start')
    row.setdefault('captures',[]).append(dict(path=str(dest.relative_to(BASE)),reason=reason,wall=time.time(),helper=helper))
    return True
def capture_status(row):
    for cap in row.get('captures',[]):
        state=api('GET','/containers/'+cap['helper']+'/json')['State']
        cap['running']=state['Running'];cap['oom_killed']=state['OOMKilled'];cap['exit_code']=state['ExitCode']
        if state['OOMKilled']:row['observation_oom']=True
def sample(row):
    job=OUT/row['label'];runs=list((job/'build/tigon').glob('sim-*'))
    if not runs:return
    run=runs[0];row['run']=str(run.relative_to(BASE));result=run/'result.json'
    commits={};phase={};tick=0;insts=0
    for p in run.glob('node*/guest.log'):
        text=p.read_text();cs=re.findall(r'P6 TXN .*committed=(\d+)',text);commits[p.parent.name]=int(cs[-1]) if cs else 0
        ps=re.findall(r'P6 PHASE.*phase=(\w+)',text);phase[p.parent.name]=ps[-1] if ps else None
    for p in run.glob('*-pc.jsonl'):
        with p.open('rb') as f:
            f.seek(max(0,p.stat().st_size-32768));tail=f.read().decode(errors='replace')
        per={}
        for l in tail.splitlines():
            try:x=json.loads(l);per[x['cpu']]=x
            except (ValueError,KeyError):pass
        for x in per.values():tick=max(tick,int(x['tick'] or 0));insts+=int(x['insts'])
    now=time.time();old=capture_history.get(row['label'],{})
    commit_changed=now if old.get('commits')!=commits else old.get('commit_changed',now)
    all_changed=now if (old.get('tick'),old.get('insts'))!=(tick,insts) else old.get('all_changed',now)
    row.update(commits=commits,phase=phase,tick=tick,insts=insts,wall=now-row['started'],status='RUNNING',
               no_commit_seconds=now-commit_changed,no_tick_inst_seconds=now-all_changed)
    if result.exists():
        d=json.loads(result.read_text());row.update(status='PASS' if d['passed'] else 'FAIL',result=str(result.relative_to(BASE)),wall=d['elapsed_seconds'],
            checks=d['checks'],exits=d['exits_before_cleanup'],drain=d['drain_metrics'])
    container=api('GET','/containers/'+row['container']+'/json')
    row['oom_killed']=container['State']['OOMKilled']
    if container['State']['Running']:
        stats=api('GET','/containers/'+row['container']+'/stats?stream=false')
        row['memory_usage_bytes']=stats.get('memory_stats',{}).get('usage',0)
        row['memory_peak_bytes']=max(row.get('memory_peak_bytes',0),row['memory_usage_bytes'])
        try:
            proc=Path('/hostproc')/str(container['State']['Pid'])/'cgroup'
            cg=next(l.split(':',2)[2] for l in proc.read_text().splitlines() if l.startswith('0::'))
            events=Path('/hostcgroup')/cg.lstrip('/')/'memory.events'
            row['memory_events']={k:int(v) for k,v in (l.split() for l in events.read_text().splitlines())}
        except (FileNotFoundError,StopIteration,PermissionError) as e:
            if now-old.get('events_saved',0)>=60:
                exec_in(row['container'],['python3','-c',
                    'from pathlib import Path;import json,time;p=Path("/sys/fs/cgroup");d={n:(p/n).read_text() for n in ("memory.events","memory.current","memory.peak","memory.pressure") if (p/n).exists()};d["timestamp"]=time.time();Path("memory-cgroup.json").write_text(json.dumps(d))'])
                old['events_saved']=now
            eventfile=job/'memory-cgroup.json'
            if eventfile.exists():
                raw=json.loads(eventfile.read_text());row['memory_events']={k:int(v) for k,v in (l.split() for l in raw['memory.events'].splitlines())}
                row['memory_cgroup']=raw
            else:row['memory_events_error']=str(e)
    if not container['State']['Running'] and not result.exists():
        row['status']='FAIL';row['failure_class']='MISSING_RESULT_CONTAINER_EXIT';row['container_exit']=container['State']['ExitCode']
    capture_status(row)
    if row.get('oom_killed'):
        row['status']='OOM';row['failure_class']='RESOURCE_OOM_NOT_PROTOCOL'
    elif not result.exists() and ((now-all_changed>180 and tick>0) or (now-commit_changed>600 and max(commits.values(),default=0)>0) or row['wall']>42500):
        if now-old.get('captured',0)>1800:
            reason='ALL_PROGRESS_FROZEN' if now-all_changed>180 else 'COMMIT_LIVELOCK' if row['wall']<42500 else 'PRE_DEADLINE'
            if capture(row,reason):old['captured']=now
    capture_history[row['label']]=dict(commits=commits,tick=tick,insts=insts,commit_changed=commit_changed,all_changed=all_changed,captured=old.get('captured',0),events_saved=old.get('events_saved',0))
def stop_others(failed,reason='FIRST_FAIL'):
    plan=[]
    for r in rows:
        s=api('GET','/containers/'+r['container']+'/json')
        if (failed is not None and r is failed) or not s['State']['Running']:continue
        plan.append(dict(container=r['container'],state=s['State'],top=api('GET',f"/containers/{r['container']}/top?ps_args=-eo%20pid,args")))
    atomic(OUT/'stop-plan.json',plan);print('EXACT_STOP_PLAN',json.dumps(plan),flush=True)
    for p in plan:
        # Re-enumerate exact namespace PIDs before killing selected processes.
        name=p['container'];exec_in(name,['bash','-lc','ps -eo pid,args > /work/stop-before.txt'])
        job=next(OUT/r['label'] for r in rows if r['container']==name)
        lines=(job/'stop-before.txt').read_text().splitlines();pids=[]
        for line in lines:
            match=re.match(r'\s*(\d+)\s+(.+)',line)
            if match and Path(match[2].split()[0]).name in ('gem5.fast','ubio','networksim'):
                pids.append(int(match[1]))
        atomic(job/'stopped-for-first-fail.json',dict(reason=reason,failed=failed['label'] if failed else None,pids=pids))
        for pid in pids:
            if api('GET','/containers/'+name+'/json')['State']['Running']:
                exec_in(name,['kill','-9',str(pid)])
        if api('GET','/containers/'+name+'/json')['State']['Running']:exec_in(name,['bash','-lc','ps -eo pid,args > /work/stop-after.txt'])
        atomic(job/'stop-verification.json',dict(state=api('GET','/containers/'+name+'/json')['State'],selected_pids=pids))
        for r in rows:
            if r['container']==name:r['status']='STOPPED_'+reason
for batch in range(MAX_RUNS//PARALLEL):
    while not memory_admission():
        guard=pressure();atomic(OUT/'pressure-guard.json',dict(status='BLOCK_NEW_RUNS',**guard))
        print('BLOCK_NEW_RUNS',json.dumps(guard),flush=True);time.sleep(15)
    batchrows=[launch(batch*PARALLEL+i+1) for i in range(PARALLEL)]
    atomic(OUT/'status.json',dict(rows=rows,batch=batch+1));print('STARTED_BATCH',batch+1,json.dumps(batchrows),flush=True)
    while True:
        guard=pressure()
        with (OUT/'pressure.jsonl').open('a') as f:f.write(json.dumps(guard)+'\n')
        atomic(OUT/'host-pressure.json',guard)
        if guard['reserve_breached'] or guard['pressure_high']:
            atomic(OUT/'pressure-guard.json',dict(status='BLOCK_NEW_RUNS_AND_STOP_OWN_CAMPAIGN',**guard))
            print('PRESSURE_GUARD',json.dumps(guard),flush=True)
            stop_others(None,'PRESSURE_GUARD')
            atomic(OUT/'complete.json',dict(reason='PRESSURE_GUARD',rows=rows,host_pressure=guard));raise SystemExit(0)
        for r in batchrows:sample(r)
        atomic(OUT/'status.json',dict(timestamp=time.time(),rows=rows,batch=batch+1))
        with (OUT/'progress.jsonl').open('a') as f:f.write(json.dumps(dict(timestamp=time.time(),rows=batchrows))+'\n')
        failures=[r for r in batchrows if r['status']=='FAIL']
        if failures:
            failed=failures[0];atomic(OUT/'first-fail.json',failed);stop_others(failed)
            atomic(OUT/'complete.json',dict(reason='FIRST_FAIL',rows=rows,failed=failed));raise SystemExit(0)
        if all(r['status'] in ('PASS','OOM') for r in batchrows):
            atomic(OUT/f'batch-{batch+1}-complete.json',batchrows)
            print('BATCH_TERMINAL',batch+1,'PASS',sum(r['status']=='PASS' for r in batchrows),'OOM',sum(r['status']=='OOM' for r in batchrows),flush=True);break
        time.sleep(15)
atomic(OUT/'complete.json',dict(reason='MAX_ATTEMPTS_COMPLETE',max_runs=MAX_RUNS,rows=rows))
