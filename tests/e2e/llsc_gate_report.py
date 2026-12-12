#!/usr/bin/env python3
"""Summarize strict runner outcomes and raw Home/CPU evidence, not ticks."""
import collections
import json
import pathlib
import re
import subprocess


def fields(text):
    return dict(re.findall(r'([A-Za-z_]+)=([^\s]+)',text))


def number(value):
    return int(value=='true') if value in ('true','false') else int(value,0)


def main():
    if not pathlib.Path('/.dockerenv').exists():
        raise SystemExit('Docker ubcc-dev:ubuntu20.04 required')
    root=pathlib.Path(__file__).resolve().parents[2]
    base=root/'logs/llsc_unified_verified_gate'
    results=json.loads((base/'merged_results.json').read_text())
    summary=[]
    for result in sorted(results,key=lambda r:(r['group'],r['nodes'],r['tc'],r['arm'],r['repeat'])):
        log=pathlib.Path(result['log'])
        counts=collections.Counter()
        per_monitor=collections.Counter()
        identities=set()
        revokes=collections.Counter()
        max_wait=0
        accepted={}
        returned=collections.Counter()
        for path in sorted(log.glob('ubio*/*.log'))+sorted(log.glob('gem5*/*.log')):
            with path.open(errors='replace') as stream:
                for line in stream:
                    if '[ATOMIC]' in line:
                        e=fields(line)
                        k=tuple(e.get(f) for f in ('home','session','node','socket','reqId'))
                        if e['phase']=='QUEUED':
                            accepted.setdefault(k,number(e['tick']))
                        if e['phase']=='ACCEPT' and k in accepted:
                            max_wait=max(max_wait,number(e['tick'])-accepted[k])
                        if e['phase']!='COMMIT':
                            continue
                        if k in identities:
                            raise ValueError('duplicate raw commit '+str(k))
                        identities.add(k)
                        counts['commits']+=1
                        op=number(e['op'])
                        counts['ll']+=op==3
                        counts['sc']+=op==4
                        counts['sc_success']+=op==4 and number(e['success'])
                        counts['writes']+=number(e['didWrite'])
                        if op==4 and number(e['success']):
                            per_monitor[(e['node'],e.get('cpu',''),e.get('context',''),e.get('contextGeneration',''))]+=1
                    elif '[ATOMIC-REVOKE]' in line and 'phase=RESERVATION_REVOKE' in line:
                        e=fields(line); revokes[e.get('reason','unknown')]+=1
                    elif '[ATOMIC-CPU]' in line and 'phase=RETURN' in line:
                        e=fields(line); returned[(e.get('node'),e.get('cpu'))]+=1
        guest=[]
        for path in log.glob('simout*.log'):
            for line in path.read_text().splitlines():
                if '[M1-RESULT]' in line or '[SE-RESULT]' in line or '[M1-FINAL]' in line:
                    guest.append(line)
        evidence=dict(result,home=dict(counts),sc_per_monitor={':'.join(k):v for k,v in per_monitor.items()},
            cpu_returns={':'.join(k):v for k,v in returned.items()},revokes=dict(revokes),
            max_admitted_wait_ticks=max_wait,guest=guest)
        summary.append(evidence)
    hashes=subprocess.check_output(['sha256sum','build/ARM/gem5.opt','build/bin/ubio','build/bin/networksim'],cwd=root,text=True)
    frozen=(base/'SHA256SUMS').read_text()
    assert frozen==hashes,'test artifact hash changed'
    report=dict(total=len(summary),passed=sum(r['status']=='PASS' for r in summary),
        failed=[r for r in summary if r['status']!='PASS'],sha256=hashes,tests=summary)
    (base/'evidence_summary.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(dict(total=report['total'],passed=report['passed'],failed=len(report['failed'])),indent=2))
    for r in summary:
        print(r['group'],str(r['nodes'])+'n1s','TC'+str(r['tc']),r['arm'],'repeat='+str(r['repeat']),
              'rounds='+str(r['rounds']),r['status'],r['watchdog'],r['home'],r['revokes'])
    return int(bool(report['failed']))


if __name__=='__main__':
    raise SystemExit(main())
