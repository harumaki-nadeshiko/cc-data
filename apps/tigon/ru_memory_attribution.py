"""Read-only per-run15s memory attribution; executes inside the run's cgroup."""
import argparse
import heapq
import json
import os
from pathlib import Path
import re
import time

assert Path('/.dockerenv').exists(), 'Docker required'
p=argparse.ArgumentParser();p.add_argument('--interval',type=float,default=15);a=p.parse_args()
root=Path('/work');out=root/'attribution';out.mkdir(exist_ok=True)
start=time.time();sequence=0
def text(path):
    try:return path.read_text(errors='replace')
    except (FileNotFoundError,ProcessLookupError,PermissionError):return ''
def kv(s):
    result={}
    for line in s.splitlines():
        pair=line.replace(':',' ').split()
        if len(pair)>=2:
            try:result[pair[0]]=int(pair[1])*(1024 if len(pair)>2 and pair[2]=='kB' else 1)
            except ValueError:pass
    return result
def tail(path,length=65536):
    try:
        with path.open('rb') as f:
            f.seek(max(0,path.stat().st_size-length));return f.read().decode(errors='replace')
    except FileNotFoundError:return ''
def mappings(path):
    # Retain only a bounded heap of the largest mappings per category.
    heaps={k:[] for k in ('anonymous','heap','file','special')};totals={k:dict(Rss=0,Pss=0,Size=0) for k in heaps}
    current=None;ordinal=0
    def add(m):
        nonlocal ordinal
        if not m:return
        ordinal+=1;cat=m['category'];rss=m.get('Rss',0)
        for k in totals[cat]:totals[cat][k]+=m.get(k,0)
        heapq.heappush(heaps[cat],(rss,ordinal,m))
        if len(heaps[cat])>5:heapq.heappop(heaps[cat])
    try:
        with path.open(errors='replace') as stream:
            for line in stream:
                if re.match(r'^[0-9a-f]+-[0-9a-f]+ ',line):
                    add(current);cols=line.split(None,5);name=cols[5].strip() if len(cols)>5 else ''
                    cat='heap' if name=='[heap]' else 'file' if name.startswith('/') else 'anonymous' if not name or name.startswith('[anon') else 'special'
                    current=dict(range=cols[0],permissions=cols[1],path=name,category=cat)
                elif current is not None:
                    key=line.split(':',1)[0]
                    if key in ('Size','Rss','Pss','Private_Clean','Private_Dirty','Shared_Clean','Shared_Dirty','Anonymous','Swap'):
                        current.update(kv(line))
            add(current)
    except (FileNotFoundError,ProcessLookupError,PermissionError) as e:return dict(error=str(e))
    return dict(totals=totals,largest={k:[r[2] for r in sorted(h,reverse=True)] for k,h in heaps.items()})
def processes():
    rows=[]
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():continue
        args=text(proc/'cmdline').replace('\0',' ').strip()
        exe=args.split(' ',1)[0] if args else ''
        role=Path(exe).name
        if role not in ('gem5.fast','ubio','networksim'):
            if 'ru_memory_attribution.py' in args:role='attribution_collector'
            elif any(s in args for s in ('run_sim.py','ru_campaign.py','ru_attribution_run.py')):role='runner'
            else:continue
        try:
            stat=text(proc/'stat');startticks=stat[stat.rfind(')')+2:].split()[19]
            row=dict(pid=int(proc.name),start_ticks=int(startticks),role=role,args=args,
                     status=kv(text(proc/'status')),smaps_rollup=kv(text(proc/'smaps_rollup')),
                     mappings=mappings(proc/'smaps'))
            rows.append(row)
        except (IndexError,ValueError,ProcessLookupError):continue
    return rows
def progress():
    runs=sorted((root/'build/tigon').glob('sim-*'));result=dict(nodes={},run=None)
    if not runs:return result
    run=runs[-1];result['run']=str(run);result['terminal']=(run/'result.json').exists()
    for g in run.glob('node*/guest.log'):
        t=text(g);cs=re.findall(r'P6 TXN .*committed=(\d+)',t);ph=re.findall(r'P6 PHASE .*phase=(\w+)',t)
        result['nodes'][g.parent.name]=dict(commits=int(cs[-1]) if cs else 0,phase=ph[-1] if ph else 'init',
            guest_markers=[l for l in t.splitlines() if l.startswith('P6 PHASE')])
    for pc in run.glob('*-pc.jsonl'):
        per={}
        for line in tail(pc).splitlines():
            try:x=json.loads(line);per[x['cpu']]=x
            except (ValueError,KeyError):pass
        node='node'+pc.name.split('-')[1];r=result['nodes'].setdefault(node,dict(commits=0,phase='init'))
        r.update(tick=max((int(x.get('tick') or 0) for x in per.values()),default=0),
            insts=sum(int(x.get('insts',0)) for x in per.values()),pcs=per)
    # Evidence files are counted as disk bytes, not attributed again as RSS.
    files=list(run.glob('*'))+list(run.glob('node*/*'))
    result['evidence_bytes']=sum(f.stat().st_size for f in files if f.is_file())
    return result
while True:
    began=time.monotonic();cg=Path('/sys/fs/cgroup');sequence+=1
    sample=dict(sequence=sequence,wall_epoch=time.time(),elapsed=time.time()-start,scope='bytes; mapping RSS may overlap shared pages',
        cgroup={n:(int(text(cg/n).strip() or 0) if n in ('memory.current','memory.peak','memory.max') else kv(text(cg/n)) if n in ('memory.stat','memory.events') else text(cg/n))
                for n in ('memory.current','memory.peak','memory.max','memory.stat','memory.events','memory.pressure')},
        processes=processes(),progress=progress())
    sample['collection_seconds']=time.monotonic()-began
    with (out/'memory.jsonl').open('a') as f:f.write(json.dumps(sample,separators=(',',':'))+'\n')
    tmp=out/'latest.tmp';tmp.write_text(json.dumps(sample));tmp.replace(out/'latest.json')
    if (out/'stop-collection').exists():break
    time.sleep(max(0.1,a.interval-(time.monotonic()-began)))
