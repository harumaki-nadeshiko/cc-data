#!/usr/bin/env python3
"""Docker-only independent post-run lifecycle gate; never rewrites a run verdict."""
import argparse
import json
from pathlib import Path
import re

import phase4_baseline as base


def main():
    assert Path('/.dockerenv').exists()
    p=argparse.ArgumentParser(__doc__);p.add_argument('--root',type=Path,required=True);a=p.parse_args()
    runs=[]
    for path in sorted(a.root.glob('*/*/result.json')):
        r=json.loads(path.read_text()); out=path.parent; nodes={}
        for n,d in r['per_node'].items():
            qpath=out/('node'+n)/'quiescence.json'; q=json.loads(qpath.read_text()) if qpath.exists() else {}
            obs={}
            for name in ('gem5-'+n,'ubio-'+n):
                o=base.Observer(out/(name+'.audit-unused'))
                o.last=r.get('observers',{}).get(name,{}).get('last',{})
                o.counts.update(r.get('observers',{}).get(name,{}).get('counters',{}))
                obs[name]=o
            current=base.inspect_node(out,int(n),r['transactions_per_worker'],obs,r['exits_before_cleanup'])
            allzero=(q.get('passed') is True and q.get('local_pending')==0 and q.get('home_zero') is True and
                q.get('network_zero') is True and q.get('all_peer_pending_zero') is True and
                all(v.get('pending')==0 for v in q.get('final_peers',[])) and len(q.get('final_peers',[]))==r['nodes'])
            nodes[n]=dict(quiescence=q, current_failed_checks=[k for k,v in current['checks'].items() if not v],
                all_zero_quiescence=allzero, sim_seconds=current['sim_seconds'],counts={k:d[k] for k in ('requests','returns','committed')},
                protocol=d['protocol_responsibilities'],wal_bytes=d['wal_bytes'],ring=d['ring'],drain=d['drain'])
        text='\n'.join(p.read_text(errors='replace').split('P4 TERMINAL TAIL',1)[0] for p in out.glob('*.log'))
        post_drop=len(re.findall(r'\[POST-EXIT-DROP\]',text))
        lifecycle=all(d['all_zero_quiescence'] and not d['current_failed_checks'] for d in nodes.values()) and post_drop==0
        runs.append(dict(path=str(out),original_status=r['status'],original_result_sha256=base.sha(path),
            lifecycle_passed=lifecycle,status='BLOCKED_EVIDENCE' if lifecycle else 'FAIL',passed=False,
            wall_seconds=r['wall_seconds'],counts=r['counts'],exits=r['exits_before_cleanup'],per_node=nodes,
            post_exit_drops=post_drop,errors=r['errors'],sha256=r['artifacts']))
    active=[]
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():continue
        try:
            argv=(p/'cmdline').read_bytes().split(b'\0')
            if Path(argv[0].decode()).name in ('gem5-validate.fast','ubio','networksim'):
                active.append(dict(pid=int(p.name),argv=[x.decode(errors='replace') for x in argv if x]))
        except (OSError,ValueError):pass
    base.save(a.root/'quiescence-audit.json',dict(runs=runs,active_simulator_children=active,
        audit_sha256=base.sha(Path(__file__)),gate_sha256=base.sha(Path(base.__file__)),passed=False))
    for r in runs:
        print(json.dumps({k:r[k] for k in ('path','original_status','lifecycle_passed','status','wall_seconds','counts','post_exit_drops','errors')}))
    print('active',active)


if __name__=='__main__':main()
