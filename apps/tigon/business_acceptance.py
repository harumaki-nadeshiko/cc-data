"""A-only acceptance helpers. No protocol/drain success is inferred here."""
from pathlib import Path
import json
import re
import time

def responsibility_evidence(sample,required):
    if not sample:return dict(status='MISSING_SAMPLE',counts={},empty_proved=False)
    counts={}
    for line in sample.get('state',{}).values():
        for k,v in re.findall(r'(\w+)=(\d+)(?=\s|$)',line):counts[k]=int(v)
    missing=[k for k in required if k not in counts]
    return dict(status='MISSING_COUNTERS' if missing else 'OBSERVED',counts=counts,
        missing=missing,empty_proved=not missing and all(counts[k]==0 for k in required),
        sample_wall=sample.get('last_wall'),scope='last emitted sample, not current atomic snapshot')

def memory_snapshot(base=Path('/sys/fs/cgroup')):
    result={}
    for name in ('memory.current','memory.peak','memory.events'):
        try:
            text=(base/name).read_text()
            result[name]={k:int(v) for k,v in (line.split() for line in text.splitlines())} if name.endswith('events') else int(text)
        except (OSError,ValueError) as exc:
            result[name]=None;result.setdefault('errors',[]).append(str(exc))
    if result.get('memory.events') is None and (base/'memory/memory.usage_in_bytes').exists():
        # cgroup-v1 fallback (Docker cgroupfs). There is no v2 events file here;
        # use failcnt as the OOM rejection counter and expose the source.
        try:
            result['memory.current']=int((base/'memory/memory.usage_in_bytes').read_text())
            result['memory.peak']=int((base/'memory/memory.max_usage_in_bytes').read_text())
            failcnt=int((base/'memory/memory.failcnt').read_text())
            oom=0
            try:
                for line in (base/'memory/memory.oom_control').read_text().splitlines():
                    if line.startswith('oom_kill '): oom=int(line.split()[1])
            except OSError: pass
            result['memory.events']=dict(low=0,high=0,max=0,oom=failcnt,oom_kill=oom,oom_group_kill=0)
            result['evidence_source']='cgroup-v1'
        except (OSError,ValueError) as exc:
            result.setdefault('errors',[]).append(str(exc))
    return result

def oom_gate(samples):
    # Missing memory evidence is not an implicit zero. A run uses a fresh cgroup.
    if not samples:return False
    for sample in samples:
        events=sample.get('memory.events')
        if events is None or any(events.get(k,0)>0 for k in ('oom','oom_kill')):return False
    return True

class CleanupRounds:
    """A fixed number of best-effort dispatch rounds; never a wall deadline.

    Each round observes state, gives existing children another scheduling
    opportunity and returns. Simulated tick deltas are recorded, not fabricated.
    """
    def __init__(self,limit=60):
        if not 1<=limit<=1024:raise ValueError('cleanup rounds must be 1..1024')
        self.limit=limit;self.rounds=0
    def step(self):
        if self.rounds<self.limit:self.rounds+=1
        return self.rounds==self.limit

def load_json(path):
    try:return json.loads(path.read_text())
    except (OSError,ValueError):return None

def node_snapshot(out,node):
    # Captured at runner observation of arrival, not an atomic cross-process
    # simulator snapshot. Retain original last_wall/tick to expose sample age.
    capture_start=time.time()
    text=(out/f'node{node}/guest.log').read_text()
    pcs=[]
    try:
        with (out/f'gem5-{node}-pc.jsonl').open('rb') as f:
            f.seek(0,2);size=f.tell();f.seek(max(0,size-65536))
            lines=f.read().decode(errors='replace').splitlines()
        latest={}
        for line in lines:
            try:r=json.loads(line);latest[str(r['cpu'])]=r
            except (ValueError,KeyError):continue
        pcs=list(latest.values())
    except OSError:pass
    wal=out/f'wal{node}_group_commit.txt'
    log=out/f'gem5-{node}.log'
    ep=load_json(out/f'gem5-{node}-live.json')
    homes={p.name:load_json(p) for p in out.glob(f'ubio-{node}*-live.json')}
    ep_evidence=responsibility_evidence(ep,('ordinary_pending','order_children','pending_clear','pending_publication','pending_release','pending_order_ack'))
    home_evidence={k:responsibility_evidence(v,('outstanding','pending_requesters','resident_waiters','atomic_active','atomic_waiters','atomic_tokens','atomic_turns','atomic_continuation_credits')) for k,v in homes.items()}
    return dict(node=node,commits=[int(x) for x in re.findall(r'P6 TXN .*committed=(\d+)',text)],
        phases=[l for l in text.splitlines() if 'P6 PHASE' in l],pc=pcs,
        ep=ep,homes=homes,responsibilities=dict(ep=ep_evidence,homes=home_evidence,
            io_output_evidence='NOT_EXPORTED_BY_A06_LIVE_COUNTERS'),
        capture_start_wall=capture_start,capture_end_wall=time.time(),
        sample_age_seconds={k:time.time()-v['last_wall'] for k,v in dict(homes,ep=ep).items() if v and 'last_wall' in v},
        wal_bytes=wal.stat().st_size if wal.exists() else 0,
        fsync_observed=bool(re.search(r'\[P3-.*(?:fdatasync|fsync)',log.read_text())) if log.exists() else False,
        memory=memory_snapshot(),snapshot_kind='runner_observed_arrival_nonatomic')

def outstanding_records(live):
    records=[]
    for component,sample in live.items():
        if not sample:continue
        for kind,line in sample.get('state',{}).items():
            fields=dict(re.findall(r'(\w+)=([^\s]+)',line))
            if 'pa' not in fields and 'line' not in fields:continue
            records.append(dict(component=component,event=kind,
                pa=fields.get('pa',fields.get('line')),reqId=fields.get('reqId',fields.get('parent')),
                owner=fields.get('owner','UNAVAILABLE: event omits context owner'),
                phase=fields.get('phase','UNAVAILABLE: event omits phase'),
                home=fields.get('home','UNAVAILABLE: event omits route'),
                requester=fields.get('requester',fields.get('node','UNAVAILABLE: event omits requester')),
                kind=fields.get('type','ReadReq' if kind=='RU-RECOVERY-BLOCKED' and fields.get('phase')=='read' else 'UNAVAILABLE: event omits operation'),
                completeness='partial_log_evidence',raw=line))
    return records
