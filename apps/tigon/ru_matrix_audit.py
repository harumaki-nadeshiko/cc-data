"""Docker read-only run audit; writes atomic summaries, never manages processes."""
import argparse
from collections import Counter, deque
import hashlib
import json
from pathlib import Path
import re
import time

assert Path('/.dockerenv').exists(), 'Docker required'
p=argparse.ArgumentParser();p.add_argument('root',type=Path);a=p.parse_args()
now=time.time();root=a.root
def load(p,default=None):
    try:return json.loads(p.read_text())
    except (FileNotFoundError,json.JSONDecodeError):return default
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for b in iter(lambda:f.read(1<<20),b''):h.update(b)
    return h.hexdigest()
def fields(s):return {k:int(v) for k,v in re.findall(r'(\w+)=(\d+)',s)}
old=load(root/'matrix-summary.json',{});previous={r['run']:r for r in old.get('runs',[])}
rows=[];gates=[]
for job in sorted((root/'jobs').iterdir()):
    gate=load(job/'gated/status.json')
    if gate:gates.append(dict(job=job.name,status=gate,results=load(job/'gated/results.json',[])))
    for run in sorted((job/'build/tigon').glob('sim-*')):
        launches=[json.loads(l) for l in (run/'launches.jsonl').read_text().splitlines()] if (run/'launches.jsonl').exists() else []
        result=load(run/'result.json');env=load(run/'environment.json',{})
        cmd=next((x['command'] for x in launches if x['name']=='gem5-0'),[])
        candidate=next((Path(s).parent.name for s in cmd if s.endswith('gem5.fast')),'unknown')
        config=load(run/'topo.json',{})
        started=min((x['wall_epoch'] for x in launches),default=run.stat().st_mtime)
        nodes={};recovery={};states={};errors=[];pcs={};caps=[];recovery_scope={};event_totals={};blocked={}
        for f in run.glob('node*/guest.log'):
            text=f.read_text(errors='replace');n=int(f.parent.name[4:])
            commits=[(int(c),int(ns)) for c,ns in re.findall(r'P6 TXN .*committed=(\d+) ns=(\d+)',text)]
            rings=re.findall(r'P6 RING_FINAL.*head=(\d+) tail=(\d+) count=(\d+) ready=(\d+)',text)
            wal=run/('wal%d_group_commit.txt'%n)
            err=f.parent/'guest.err';errtext=err.read_text(errors='replace') if err.exists() else ''
            nodes[str(n)]=dict(commits=commits[-1][0] if commits else 0,last_commit_ns=commits[-1][1] if commits else None,
                ring=list(map(int,rings[-1])) if rings else None,wal_bytes=wal.stat().st_size if wal.exists() else 0,
                drain=load(f.parent/'drain.json'),phase=re.findall(r'P6 PHASE.*phase=(\w+)',text)[-1:] or None,
                abort_samples=errtext.count('abort: 1'),error_tail=errtext[-1000:])
        for f in run.glob('*-pc.jsonl'):
            per={}
            for l in f.open(errors='replace'):
                try:x=json.loads(l);per[x['cpu']]=x
                except (ValueError,KeyError):pass
            pcs[f.stem]=per
        for f in run.glob('*.log'):
            count=Counter();last={}
            for line in f.open(errors='replace'):
                for tag in ('ORDER-STATE','UBCC-STATE','HOME-ORDER-STATE','HOME-STATE','RU-AFTER-STATE'):
                    if '['+tag+']' in line:last[tag]=line.strip()
                if '[RU-RECOVERY]' in line:
                    m=re.search(r'phase=(\w+)',line)
                    if m:count[m.group(1)]+=1
                if 'panic:' in line or 'fatal:' in line:errors.append(line.strip())
            live=load(run/(f.stem+'-live.json'))
            if live:
                last.update(live['state']);count=Counter(live['recovery']);blocked[f.name]=live['blocked']
            if f.stat().st_size>=16<<20 and not live:caps.append(f.name)
            recovery_scope[f.name]='full_stream' if live else 'retained_log_lower_bound' if f.name in caps else 'retained_log'
            if last:states[f.name]=last
            if count:recovery[f.name]=dict(count)
        for f in run.glob('*-event-buckets.json'):
            buckets=load(f,{})
            tags=Counter()
            for counts in buckets.get('buckets',{}).values():tags.update(counts)
            event_totals[f.name]={k:v for k,v in tags.items() if k.startswith('RU-')}
        digest=result.get('sha256',{}).copy() if result else {}
        if not digest:
            for binary in ('gem5.fast','ubio'):
                path=job/'build/tigon/existing-sharer-ru-20261113'/candidate/binary
                if path.exists():digest[str(path.relative_to(job))]=sha(path)
        guest=job/'build/tigon/bench_ycsb.elf'
        if guest.exists() and 'build/tigon/bench_ycsb.elf' not in digest:digest['build/tigon/bench_ycsb.elf']=sha(guest)
        ticks=[int(x.get('tick') or 0) for cp in pcs.values() for x in cp.values()]
        state_ticks=[int(t) for tags in states.values() for line in tags.values() for t in re.findall(r'\btick=(\d+)',line)]
        for node in nodes.values():
            if node['drain']:ticks.append(node['drain'].get('end_tick',0))
        r=dict(job=job.name,run=str(run.relative_to(root)),candidate=candidate,nodes=config.get('num_nodes'),sockets=config.get('num_sockets'),
            tx=int(env.get('TIGON_TXNS',0)),combine=int(env.get('UBCC_RU_COMBINE',0)),started=started,
            status=('PASS' if result['passed'] else 'FAIL') if result else 'ACTIVE',wall=result['elapsed_seconds'] if result else now-started,
            sim_tick=max(ticks,default=0),node_metrics=nodes,recovery=recovery,recovery_scope=recovery_scope,
            stream_tag_totals=event_totals,recovery_blocked=blocked,states=states,pcs=pcs,log_capped_without_live=caps,
            failures={n:[k for k,v in c.items() if not v] for n,c in result['checks'].items()} if result else {},errors=errors,sha256=digest,
            result_file=str((run/'result.json').relative_to(root)) if result else None,
            latest_evidence_mtime=max((p.stat().st_mtime for p in run.glob('*-pc.jsonl')),default=None),
            exits=result.get('exits_before_cleanup') if result else None,
            sim_seconds=max(ticks,default=0)/1e12)
        r['last_state_tick']=max(state_ticks,default=0)
        r['sim_tick_scope']='drain_end_or_last_thread_sample; not simulated ROI'
        if result and not result['passed']:
            r['failure_reason']='deadline_43200s_no_terminal_guest_exit' if all(v is None for v in r['exits'].values()) and r['wall']>=43200 else 'failed_result_checks'
        prev=previous.get(r['run'])
        if prev and 'node_metrics' in prev:
            r['delta']=dict(seconds=now-old['timestamp'],commits={n:x['commits']-prev['node_metrics'].get(n,{}).get('commits',0) for n,x in nodes.items()},
                sim_tick=r['sim_tick']-prev.get('sim_tick',0),insts={f:{cpu:int(x.get('insts',0))-int(prev.get('pcs',{}).get(f,{}).get(cpu,{}).get('insts',0)) for cpu,x in cp.items()} for f,cp in pcs.items()})
        if result:r['progress_class']='TERMINAL'
        elif r.get('delta',{}).get('commits') and any(r['delta']['commits'].values()):r['progress_class']='COMMITS_ADVANCING'
        elif r.get('delta',{}).get('seconds',0)>=60:
            r['progress_class']='NO_COMMIT_INTERVAL_REQUIRES_DIAGNOSIS'
        else:r['progress_class']='BASELINE_SAMPLE'
        rows.append(r)
cells=[]
for n,s,t in [(2,1,64),(2,1,128),(2,2,32),(4,1,32),(8,1,32)]:
    for c in (0,1):
        matches=[r for r in rows if r['candidate']=='stage3-candidate-09' and (r['nodes'],r['sockets'],r['tx'],r['combine'])==(n,s,t,c)]
        # Prefer the explicitly launched matrix cell over a historical gated
        # duplicate. Keep selection stable as later duplicates finish.
        matches.sort(key=lambda r:(not r['job'].startswith('matrix09-'),r['started']))
        chosen=matches[0] if matches else None
        cells.append(dict(label=f'{n}n{s}s-{t}tx-on{c}',status=chosen['status'] if chosen else 'NOT_LAUNCHED',
            run=chosen['run'] if chosen else None,wall=chosen['wall'] if chosen else None,
            commits={k:v['commits'] for k,v in chosen['node_metrics'].items()} if chosen else {}))
summary=dict(timestamp=now,candidate='stage3-candidate-09',cells=cells,gates=gates,runs=rows)
tmp=root/'matrix-summary.tmp';tmp.write_text(json.dumps(summary,indent=2)+'\n');tmp.replace(root/'matrix-summary.json')
history=root/'audit-history';history.mkdir(exist_ok=True)
(history/(str(int(now))+'.json')).write_text(json.dumps(summary,indent=2)+'\n')
for c in cells:print(c)
for r in rows:
    print(r['job'],r['tx'],r['status'],{k:v['commits'] for k,v in r['node_metrics'].items()},r.get('delta',{}).get('commits'),r['run'])
report=root/'ru_matrix_report.py'
if report.exists():
    import subprocess
    subprocess.run(['python3',str(report),str(root)],check=True)
