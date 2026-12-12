"""Streaming summaries of memory trajectories aligned to successful commits."""
import argparse
from collections import defaultdict
import json
from pathlib import Path
import time

p=argparse.ArgumentParser();p.add_argument('root',type=Path);a=p.parse_args()
rows=[]
for job in sorted(a.root.iterdir()):
    source=job/'attribution/memory.jsonl'
    if not source.exists():continue
    first=last=peak=active_first=active_last=None;thresholds={};milestones={};role_peaks=defaultdict(int);phases={};count=0;max_interval=0;max_collection=0
    regression=defaultdict(lambda:[0,0.,0.,0.,0.])
    def point(s):
        ns=s['progress']['nodes'];roles=defaultdict(int);pss=defaultdict(int)
        for pr in s['processes']:
            roles[pr['role']]+=pr['status'].get('VmRSS',0);pss[pr['role']]+=pr['smaps_rollup'].get('Pss',0)
        return dict(wall=s['wall_epoch'],elapsed=s['elapsed'],memory=s['cgroup']['memory.current'],
            memory_stat=s['cgroup']['memory.stat'],commits={n:v['commits'] for n,v in ns.items()},
            tick=max((n.get('tick',0) for n in ns.values()),default=0),insts=sum(n.get('insts',0) for n in ns.values()),
            phases={n:v['phase'] for n,v in ns.items()},role_rss=dict(roles),role_pss=dict(pss),evidence_bytes=s['progress'].get('evidence_bytes',0))
    with source.open() as f:
        for line in f:
            try:s=json.loads(line)
            except ValueError:continue
            pt=point(s);count+=1;max_collection=max(max_collection,s['collection_seconds'])
            if first is None:first=pt
            if last:max_interval=max(max_interval,pt['wall']-last['wall'])
            last=pt
            if pt['role_rss'].get('gem5.fast',0)>0:
                if active_first is None:active_first=pt
                active_last=pt
                x=pt['elapsed']/60
                for k,v in dict(cgroup=pt['memory'],**pt['role_pss']).items():
                    y=v/2**20;z=regression[k];z[0]+=1;z[1]+=x;z[2]+=y;z[3]+=x*x;z[4]+=x*y
            if peak is None or pt['memory']>peak['memory']:peak=pt
            for k,v in pt['role_rss'].items():role_peaks[k]=max(role_peaks[k],v)
            for gib in (6,12,24,32,48):
                if pt['memory']>=gib*2**30:thresholds.setdefault(str(gib),pt)
            for percent in (0,10,50,100):
                if len(pt['commits'])==2 and min(pt['commits'].values())>=64*percent/100:milestones.setdefault(str(percent),pt)
            for n,ph in pt['phases'].items():phases.setdefault(n+':'+ph,pt)
    if not first:continue
    receipts=list((job/'build/tigon').glob('sim-*/result.json'));result=json.loads(receipts[0].read_text()) if receipts else None
    cg=job/'memory-cgroup.json';events=json.loads(cg.read_text()) if cg.exists() else {}
    seconds=max(1,last['wall']-first['wall'])
    slopes={k:(z[0]*z[4]-z[1]*z[2])/(z[0]*z[3]-z[1]*z[1]) for k,z in regression.items() if z[0]*z[3]-z[1]*z[1]>0}
    rows.append(dict(label=job.name,samples=count,first=first,last=last,peak=peak,active_first=active_first,active_last=active_last,active_pss_ols_mib_per_min=slopes,thresholds_gib=thresholds,
        commit_percent_milestones=milestones,phase_first=phases,role_rss_peaks=dict(role_peaks),
        cgroup_growth_mib_per_min=(last['memory']-first['memory'])/2**20*60/seconds,
        role_growth_mib_per_min={k:(v-first['role_rss'].get(k,0))/2**20*60/seconds for k,v in last['role_rss'].items()},
        status=('PASS' if result['passed'] else 'NONPASS_REQUIRES_EXIT_OOM_CLASSIFICATION') if result else 'ACTIVE',
        outcome=result and dict(wall=result['elapsed_seconds'],exits=result['exits_before_cleanup'],drain=result['drain_metrics']),
        max_sample_interval_seconds=max_interval,max_collection_seconds=max_collection,raw=str(source),cgroup_events=events))
summary=dict(timestamp=time.time(),scope='sampled peaks; commit milestones require both nodes; slopes first-to-last, not leak proof',runs=rows)
tmp=a.root/'attribution-summary.tmp';tmp.write_text(json.dumps(summary,indent=2)+'\n');tmp.replace(a.root/'attribution-summary.json')
for r in rows:
    l=r['last'];stat=l['memory_stat'];print(r['label'],r['status'],'samples',r['samples'],'commits',l['commits'],'GiB',round(l['memory']/2**30,3),
        'rolesGiB',{k:round(v/2**30,3) for k,v in l['role_rss'].items()},'anon/file/slab GiB',*[round(stat.get(k,0)/2**30,3) for k in ('anon','file','slab')],
        'active-gem5-PSS-slopeMiB/min',round(r['active_pss_ols_mib_per_min'].get('gem5.fast',0),2),'thresholds',list(r['thresholds_gib']))
