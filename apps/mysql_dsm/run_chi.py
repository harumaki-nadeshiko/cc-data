#!/usr/bin/env python3
"""P5 split CHI/UBIO/networksim launcher with bounded evidence and fail-closed gates."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import signal
assert Path('/.dockerenv').exists(),'Docker-only'
ROOT=Path(__file__).resolve().parents[2]
p=argparse.ArgumentParser()
p.add_argument('--out',type=Path,required=True)
p.add_argument('--nodes',type=int,choices=(2,4,8),default=2)
p.add_argument('--mode',choices=('probe','version','prepare','recover','shutdown-probe'),default='probe')
p.add_argument('--contexts',type=int,default=2)
p.add_argument('--timeout',type=int,default=600)
p.add_argument('--profile',choices=('ubcc','ha-vi'),default='ubcc')
p.add_argument('--gem5',type=Path,default=ROOT/'build/mysql_dsm/gem5-chi.fast')
p.add_argument('--binary',type=Path,default=ROOT/'build/mysql_dsm/chi_probe.arm')
p.add_argument('--prior',type=Path,help='successful prepare run; copy each local datadir/journal into fresh transport session')
p.add_argument('--evidence',choices=('summary','full','failed','retry','debug'),default='summary')
p.add_argument('--observe',action='store_true')
p.add_argument('--debug-flags',default='')
p.add_argument('--debug-file',default='chi-window.gz',help='debug output path; may contain {node}')
p.add_argument('--debug-compress',action='store_true',help='feed plain debug into per-node gzip via FIFO')
p.add_argument('--debug-start',type=int,default=162640000000)
p.add_argument('--debug-end',type=int,default=162650000000)
p.add_argument('--gdb-node',type=int,default=-1)
p.add_argument('--cpu',choices=('o3','timing'),default='o3')
p.add_argument('--sync-ps',type=int,default=2500)
p.add_argument('--prior-admission',type=Path,help='explicit independently audited prepare receipt; original result remains unchanged')
a=p.parse_args()
mysql_mode=a.mode in ('prepare','recover','shutdown-probe')
if mysql_mode and a.binary.name=='chi_probe.arm':
    p.error('MySQL mode requires --binary build/mysql_dsm/mysql_dsm.chi.arm')
compressors=[]
out=a.out.resolve();out.mkdir(parents=True,exist_ok=False)
ipc=out/'ipc';ipc.mkdir()
if a.debug_compress:
    for n in range(a.nodes):
        fifo=out/('chi-debug-%d.fifo'%n)
        if fifo.exists(): fifo.unlink()
        os.mkfifo(fifo)
        gz=out/('chi-window-%d.gz'%n)
        fh=open(gz,'wb')
        proc=subprocess.Popen(['sh','-c','cat "$1" | gzip -1 -c','sh',str(fifo)],stdout=fh,stderr=subprocess.STDOUT)
        compressors.append((proc,fh))
order=out/'order';order.mkdir()
rootfs=ROOT/'apps/phase3/transparent/mysql-rootfs'
env={k:v for k,v in os.environ.items() if not k.startswith(('EP_','M1_','E2E_','UBCC_','OURCC_','DSM_','P3_'))}
env.update(DSM_SEGMENT_BYTES=str(2<<30),UBCC_IPC_DIR=str(ipc),M1_SESSION_ID=str(time.time_ns()),
    EP_SE_PRIMITIVES='1',EP_OUTER_ORDER='1',EP_ORDER_DOMAIN='wide-ISH',M1_LLSC_MODE='token',
    EP_SILENT_UPGRADE='0',EP_DIRECT_FWD='0',EP_HA_PROFILE=a.profile,OURCC_CLEAR_PROFILE='ack',
    EP_ORDER_EVIDENCE_ROOT=str(order),EP_SYNC_INTERVAL_PS=str(a.sync_ps),EP_LINK_LATENCY_PS=str(a.sync_ps),
    EP_TRACE_PERF='sample',EP_TRACE_PERF_MAX='2000')
env['EP_ORDER_EVIDENCE']='1' if a.evidence=='full' else '0'
if a.evidence in ('failed','retry'):env['EP_ORDER_EVIDENCE_'+a.evidence.upper()]='1'
if a.evidence=='debug':env['EP_ORDER_DIAGNOSTIC']='1'
if a.observe:env['P3_OBSERVE']='1'
(out/'environment.json').write_text(json.dumps({k:v for k,v in env.items() if k.startswith(('EP_','M1_','UBCC_','DSM_','OURCC_'))},indent=2)+'\n')
topo=out/'topo.json';topo.write_text(json.dumps(dict(num_nodes=a.nodes,num_sockets=1,
    links=[[i,0,j,0,410000] for i in range(a.nodes) for j in range(i+1,a.nodes)])))
children=[];pumps=[];commands=[]
def launch(name,cmd):
    cmd=list(map(str,cmd));commands.append(dict(name=name,command=cmd))
    localenv=dict(env)
    if name=='gem5'+str(a.gdb_node):
        localenv['P5_GDB_SNAPSHOT']=str(out/'gdb-snapshot.txt')
        localenv['P5_TRANSITIONS_SOURCE']=str(ROOT/'build/mysql_dsm/se-work/gem5/build/ARM/mem/ruby/protocol/CHI/Cache_Transitions.cc')
        cmd=['gdb','-batch','-x',str(ROOT/'apps/mysql_dsm/l2_snapshot.py'),'--args']+cmd
        commands[-1]['debugger_command']=cmd
    child=subprocess.Popen(cmd,cwd=ROOT,env=localenv,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
    def pump():
        with gzip.open(out/(name+'.log.gz'),'wb') as full,(out/(name+'.summary.log')).open('wb') as brief:
            last_flush=time.monotonic()
            for line in iter(child.stdout.readline,b''):
                full.write(line)
                if time.monotonic()-last_flush>=5:
                    full.flush();last_flush=time.monotonic()
                if any(s in line for s in (b'UBCC-STATE',b'NODE-STATE',b'ORDER-STATE',b'ORDER-FENCE-SUMMARY',b'P5-CHI',b'fatal:',b'panic:',b'Traceback',b'Error:',b'P3-DEVICE-MANIFEST')):
                    brief.write(line);brief.flush()
        child.stdout.close()
    thread=threading.Thread(target=pump);thread.start()
    children.append((name,child));pumps.append(thread)
    (out/'commands.json').write_text(json.dumps(commands,indent=2)+'\n')
    (out/'pids.json').write_text(json.dumps({n:c.pid for n,c in children})+'\n')
    return child
result=dict(passed=False,mode=a.mode,nodes=a.nodes,profile=a.profile,evidence=a.evidence,
            cpu_affinity=sorted(os.sched_getaffinity(0)))
for source in ('run_chi.py','chi_config.py','chi_workload.hh','transport.hh','chi_sync.hh'):
    shutil.copy2(ROOT/'apps/mysql_dsm'/source,out/source)
started=time.monotonic()
try:
    launch('network',[ROOT/'build/bin/networksim',topo,a.nodes,1])
    ubios=[launch('ubio'+str(n),[ROOT/'build/bin/ubio','--node='+str(n),'--socket=0',
             '--num-nodes='+str(a.nodes),'--num-sockets=1','--wait-bloom-ready=1']+
             (['--home-controller=ha-vi','--ha-exact-bytes=134217728'] if a.profile=='ha-vi' else [])) for n in range(a.nodes)]
    guests=[]
    for n in range(a.nodes):
        run=out/('run'+str(n));run.mkdir()
        if mysql_mode:
            (run/('n'+str(n))).mkdir()
            if a.mode=='recover':
                if not a.prior: raise RuntimeError('--prior required for recovery')
                prior=json.loads((a.prior/'result.json').read_text())
                if not prior.get('stage_passed'):
                    if not a.prior_admission: raise RuntimeError('prior prepare did not pass')
                    from admit_prepare import admit
                    admitted=json.loads(a.prior_admission.read_text())
                    if admitted!=admit(a.prior): raise RuntimeError('prior admission evidence changed')
                    result['prior_admission']=dict(path=str(a.prior_admission),
                        sha256=hashlib.sha256(a.prior_admission.read_bytes()).hexdigest(),
                        clean_host_exit=admitted['clean_host_exit'],scope=admitted['scope'])
                    prior=admitted
                if prior['nodes']!=a.nodes: raise RuntimeError('prior node count mismatch')
                local=a.prior/('run'+str(n))
                shutil.copytree(local/('n'+str(n))/'data',run/('n'+str(n))/'data')
                for f in local.glob('decision*.log'): shutil.copy2(f,run/f.name)
                for f in local.glob('*.tsv'): shutil.copy2(f,run/f.name)
                shutil.copy2(local/('n'+str(n))/'xa-before-restart.tsv',run/('n'+str(n))/'xa-before-restart.tsv')
            else:
                shutil.copytree(ROOT/'build/mysql_dsm/1n-final/n0/data',run/('n'+str(n))/'data')
            shutil.copy2(ROOT/'apps/mysql_dsm/schema.sql',run/'schema.sql')
            (run/'auth.sql').write_text("ALTER USER 'root'@'localhost' IDENTIFIED WITH mysql_native_password BY '';\n")
        debugargs=[]
        if a.debug_flags:
            if a.debug_compress:
                debug_file=str(out/('chi-debug-%d.fifo'%n))
            else:
                debug_file=a.debug_file.replace('{node}',str(n))
            debugargs=['--debug-flags='+a.debug_flags,'--debug-start='+str(a.debug_start),
                       '--debug-end='+str(a.debug_end),'--debug-file='+debug_file]
        guests.append(launch('gem5'+str(n),[a.gem5,'-d',out/('node'+str(n))]+debugargs+[ROOT/'apps/mysql_dsm/chi_config.py',
            '--node',n,'--nodes',a.nodes,'--mode',a.mode,'--binary',a.binary.resolve(),
            '--rootfs',rootfs,'--run-dir',run,'--contexts',a.contexts,'--cpu',a.cpu]))
    end=time.monotonic()+a.timeout
    next_sample=time.monotonic()+60
    while any(g.poll() is None for g in guests):
        if any(g.poll() not in (None,0) for g in guests): break
        # gdb may return zero after stopping on SIGABRT; a panic is still failure.
        if any('panic:' in (out/('gem5'+str(n)+'.summary.log')).read_text(errors='replace')
               for n in range(a.nodes) if (out/('gem5'+str(n)+'.summary.log')).exists()): break
        if any(c.poll() not in (None,0) for c in ubios): break
        # A local UBIO normally exits after that guest's TERMINATE, possibly
        # before the host gem5 finishes its Python/exit callbacks. Do not kill
        # the remaining normal host exit just because UBIO returned zero.
        if time.monotonic()>end:
            result['safety_upper_bound_reached']=dict(wall=time.monotonic()-started,
                verdict='incomplete; safety checkpoint only, not a wall-time FAIL')
            (out/'safety-checkpoint.json').write_text(json.dumps(result,indent=2)+'\n')
            if a.mode=='shutdown-probe': raise TimeoutError('shutdown probe budget exhausted')
            end=time.monotonic()+a.timeout
        if time.monotonic()>=next_sample:
            sample=dict(wall=time.monotonic()-started,processes={})
            for name,c in children:
                if c.poll() is not None:continue
                stat=Path('/proc')/str(c.pid)/'stat'
                if stat.exists():
                    values=stat.read_text().split()
                    sample['processes'][name]=dict(pid=c.pid,user_ticks=int(values[13]),system_ticks=int(values[14]),
                        rss_pages=int(values[23]),cpu=int(values[38]))
                if name.startswith('gem5') and name!='gem5'+str(a.gdb_node):os.kill(c.pid,signal.SIGUSR1)
            with (out/'resources.jsonl').open('a') as f:f.write(json.dumps(sample)+'\n')
            next_sample=time.monotonic()+60
        time.sleep(1)
    if not all(g.poll()==0 for g in guests): raise RuntimeError('guest failed or UBIO exited early')
    drain=time.monotonic()+60
    while any(c.poll() is None for c in ubios) and time.monotonic()<drain: time.sleep(1)
    if not all(c.poll()==0 for c in ubios): raise RuntimeError('UBIO did not close')
    for n in range(a.nodes):
        guest=(out/('node'+str(n))/'p5.log').read_text()
        if a.mode=='probe': assert 'P5-CHI PROBE PASS node='+str(n) in guest
        elif a.mode=='version': assert '8.0.46' in guest
        elif a.mode=='shutdown-probe':
            markers=re.findall(r'^P5-SHUTDOWN (\S+)',guest,re.M)
            if markers!=['query-return','mysql_close-enter','mysql_close-return','main-return']:
                raise RuntimeError(f'node {n}: incomplete shutdown markers {markers}')
        else: assert 'P5-CHI COMPLETE' in guest
        brief=(out/('gem5'+str(n)+'.summary.log')).read_text()
        assert 'P5-CHI DRAIN pending=0' in brief
        order_states=re.findall(r'\[ORDER-STATE\].*',brief)
        assert order_states, 'missing ORDER state'
        for key in ('ordinary_pending','order_children','pending_fences','pending_clear',
                    'pending_publication','pending_release','pending_order_ack','store_queue_depth'):
            assert re.search(r'\b'+key+r'=0\b',order_states[-1]),order_states[-1]
        ub=(out/('ubio'+str(n)+'.summary.log')).read_text()
        states=re.findall(r'\[UBCC-STATE\].*',ub)
        if a.profile in ('ubcc','ha-vi'):
            assert states, 'missing UBCC state'
            for key in ('outstanding','pending_requesters','resident_waiters','tombstones'):
                assert re.search(r'\b'+key+r'=0\b',states[-1]), states[-1]
            homes=re.findall(r'\[HOME-ORDER-STATE\].*',ub)
            assert homes
            for key in ('ordinary_pending','clear_pending','permission_pending','publication_pending',
                        'atomic_result_ack_pending','fence_pending','fence_response_pending'):
                assert re.search(r'\b'+key+r'=0\b',homes[-1]),homes[-1]
        result.setdefault('final_protocol',{})[str(n)]=dict(
            ubcc=states[-1] if states else None,
            node=re.findall(r'\[NODE-STATE\].*',brief)[-1:])
        if mysql_mode:
            error=out/('run'+str(n))/('n'+str(n))/('server-'+a.mode+'.err')
            assert error.exists() and 'Shutdown complete' in error.read_text()
            if a.mode=='shutdown-probe' and 'P5-CHI EXIT exiting with last active thread context code 0' not in brief:
                raise RuntimeError(f'node {n}: missing normal guest exit')
    result['stage_passed']=a.mode!='shutdown-probe'
    if a.mode=='recover':
        from verify import verify
        merged=out/'oracle';merged.mkdir()
        for n in range(a.nodes):
            local=out/('run'+str(n))
            for pattern in ('*.tsv','decision*.log'):
                for f in local.glob(pattern): shutil.copy2(f,merged/f.name)
        queries={'SELECT id,balance,version FROM p5.accounts ORDER BY id':'accounts',
                 'SELECT xid,data_sql FROM p5.receipts':'receipts','SELECT xid FROM p5.aborts':'aborts','XA RECOVER':'xa-final'}
        def sql(n,q):
            path=out/('run'+str(n))/('n'+str(n))/(queries[q]+'.tsv')
            return [line.split('\t') for line in path.read_text().splitlines()]
        result['verification']=verify(merged,a.nodes,51001,5,sql)
        for n in range(a.nodes):
            d=out/('run'+str(n))/('n'+str(n))
            assert (d/'xa-before-restart.tsv').read_text()==(d/'xa-after-restart.tsv').read_text()
    result['passed']=True
    result['mysql_architecture_passed']=a.mode=='recover' and bool(result.get('verification',{}).get('passed'))
    result['acceptance_scope']=('SQL/XA paired recovery' if a.mode=='recover' else
        'shutdown probe only; no prepare or recovery' if a.mode=='shutdown-probe' else
        'SQL/XA prepare stage only' if a.mode=='prepare' else
        'real mysqld version only' if a.mode=='version' else 'DSM transport probe only; no SQL')
except Exception as error: result['error']=str(error)
finally:
    (out/'processes-before.txt').write_text(subprocess.check_output(['ps','-eo','pid,args'],text=True))
    for _,c in reversed(children):
        if a.gdb_node>=0:
            descendants=Path('/proc')/str(c.pid)/'task'/str(c.pid)/'children'
            if descendants.exists():
                for pid in descendants.read_text().split():subprocess.run(['kill','-9',pid],check=False)
        if c.poll() is None: subprocess.run(['kill','-9',str(c.pid)],check=False);c.wait()
    for thread in pumps: thread.join(timeout=30)
    for proc,fh in compressors:
        try: proc.wait(timeout=120)
        except subprocess.TimeoutExpired: proc.kill(); proc.wait()
        fh.close()
    (out/'processes-after.txt').write_text(subprocess.check_output(['ps','-eo','pid,args'],text=True))
    result.update(wall_seconds=time.monotonic()-started,exits={n:c.returncode for n,c in children},
        binaries={str(f):hashlib.sha256(f.read_bytes()).hexdigest() for f in
            (a.gem5,a.binary,ROOT/'build/bin/ubio',ROOT/'build/bin/networksim')})
    result['mysqld_sha256']=hashlib.sha256((rootfs/'usr/sbin/mysqld').read_bytes()).hexdigest()
    result['rootfs']=str(rootfs)
    (out/'result.json').write_text(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result,indent=2),flush=True)
raise SystemExit(0 if result['passed'] else 1)
