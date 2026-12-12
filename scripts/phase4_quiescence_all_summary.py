#!/usr/bin/env python3
"""Docker-only nine-cell index. Preserve prior optimized and failed attempts."""
import argparse
import json
from pathlib import Path

import phase4_baseline as base


def main():
    assert Path('/.dockerenv').exists()
    p=argparse.ArgumentParser(__doc__);p.add_argument('--root',type=Path,required=True)
    p.add_argument('--optimized',type=Path,required=True);a=p.parse_args()
    rows=[]
    for nodes in (8,2,1):
        for arm in ('vanilla','optimized','ha-vi'):
            if nodes==8 and arm=='optimized':run=a.optimized
            elif nodes==8 and arm=='ha-vi':run=a.root/'8n-ha-retry'/'8n1s-ha-vi-s901'
            elif nodes==8:run=a.root/'8n-additional'/'8n1s-vanilla-s901'
            else:run=a.root/'small'/('%dn1s-%s-s901'%(nodes,arm))
            r=json.loads((run/'result.json').read_text())
            per={}
            for n,d in r['per_node'].items():
                q=json.loads((run/('node'+n)/'quiescence.json').read_text())
                per[n]=dict(counts={k:d[k] for k in ('requests','returns','committed')},
                    sim_seconds=d['sim_seconds'],wal_bytes=d['wal_bytes'],ring=d['ring'],drain=d['drain'],
                    quiescence=q,protocol=d['protocol_responsibilities'],
                    failed_checks=[k for k,v in d['checks'].items() if not v])
            lifecycle=(r['functional_checks_passed'] and all(d['quiescence']['passed'] and
                d['quiescence']['local_pending']==0 and not d['failed_checks'] for d in per.values()))
            rows.append(dict(nodes=nodes,arm=arm,path=str(run),result_sha256=base.sha(run/'result.json'),
                original_status=r['status'],passed=False,all_functional_lifecycle_checks=lifecycle,
                wall_seconds=r['wall_seconds'],counts=r['counts'],per_node=per,exits=r['exits_before_cleanup'],
                input_trace={n:d['input_trace'] for n,d in r['per_node'].items()},
                arm_receipts_match=r['arm_receipts_match'],artifacts=r['artifacts']))
    for n in (8,2,1):
        group=[r for r in rows if r['nodes']==n]
        equal=all(r['input_trace']==group[0]['input_trace'] for r in group)
        for r in group:r['three_arm_input_equal']=equal
    failed_path=a.root/'8n-additional/8n1s-ha-vi-s901/result.json'
    failed=json.loads(failed_path.read_text())
    data=dict(passed=False,runs=rows,all_functional_lifecycle_checks=all(r['all_functional_lifecycle_checks']
        and r['three_arm_input_equal'] for r in rows), retained_failed_attempt=dict(path=str(failed_path),
        sha256=base.sha(failed_path),status=failed['status'],errors=failed['errors']),
        note='BLOCKED_EVIDENCE: independent value oracle/delivery/calibration still missing; optimized 8n reused prior fixed receipt')
    base.save(a.root/'nine-cell-summary.json',data)
    for r in rows:print(json.dumps(dict(nodes=r['nodes'],arm=r['arm'],wall=r['wall_seconds'],
        sim=[d['sim_seconds'] for d in r['per_node'].values()],counts=r['counts'],
        lifecycle=r['all_functional_lifecycle_checks'],inputs=r['three_arm_input_equal'],status=r['original_status'])))


if __name__=='__main__':main()
