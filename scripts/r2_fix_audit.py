#!/usr/bin/env python3
"""Read real frozen-build retest results; do not relabel watchdog as consistency."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re


def fields(line):
    return dict(re.findall(r'([A-Za-z_]+)=([^\s]+)',line))


def main():
    p=argparse.ArgumentParser()
    p.add_argument('output',type=Path)
    a=p.parse_args()
    summaries={}
    details=[]
    for stage in sorted(a.output.iterdir()):
        result=stage/'results.json'
        if not result.is_file(): continue
        data=json.loads(result.read_text())
        classes=defaultdict(list)
        for r in data:
            logs=Path(r['log_base'])
            category=(r['group'] if r['group'] in ('E','F','G','H') else 'TC'+str(r['tc']))
            category+='-'+r['llsc_mode']+'-'+r['contract']
            classes[category].append(r)
            evidence=[]
            for log in sorted(logs.glob('gem5*/stderr.log')):
                for line in log.read_text(errors='replace').splitlines():
                    if any(marker in line for marker in ('[SE-LLSC-EVIDENCE]','[LLSC-SUMMARY]')):
                        e=fields(line)
                        if (int(e.get('line',e.get('pa','0')),0)&0x7ffffff)==0x40000:
                            evidence.append(line)
            guest=[]
            for log in sorted(logs.glob('simout*.log')):
                guest += [line for line in log.read_text(errors='replace').splitlines()
                          if any(marker in line for marker in ('[SE-COLD]','[SE-RESULT]','[M1-RESULT]'))]
            barriers=[]
            if r['topo']=='2n2s':
                tc=r['tc']
                log=logs/f'ubio_tc{tc}_n0_s0/stdout.log'
                if log.exists():
                    for line in log.read_text(errors='replace').splitlines():
                        if '[BARRIER-ADMIT]' in line and 'seq=0 ' in line:
                            e=fields(line)
                            barriers.append(dict(source=e.get('src_gid'),wire=e.get('wire_plane_mask')))
            watchdog_path=logs/f'watchdog_tc{r["tc"]}.json'
            w=json.loads(watchdog_path.read_text()) if watchdog_path.exists() else {}
            # Periodic snapshots are not final drained-state proof. Preserve
            # nonzero gauges instead of silently treating the last tick as drain.
            gauges=('outstanding','pending_requesters','resident_waiters','tombstones',
                    'atomic_active','atomic_waiters','atomic_replay_inflight','atomic_revokes_pending',
                    'atomic_tokens','atomic_turns','atomic_continuation_credits','cpu_pending_atomics','pending_release')
            home_snapshots=[]
            for s in w.get('snapshots',[]):
                if '[UBCC-STATE]' in s:
                    e=fields(s)
                    home_snapshots.append({k:e.get(k) for k in ('tick',)+gauges if k in e})
            details.append(dict(stage=stage.name,item_id=r['item_id'],old_item_id=r.get('old_item_id'),
                                mode=r['llsc_mode'],contract=r['contract'],rounds=r['rounds'],
                                status=r['status'],reason=r['reason'],log_base=r['log_base'],
                                watchdog=r.get('watchdog_status'),business=w.get('business'),
                                pending=w.get('pending'),oldest=w.get('oldest'),
                                turns=w.get('turns'),queued=w.get('queued'),
                                home_snapshots=home_snapshots,barrier_first_generation=barriers,
                                exit_code=r['exit_code'],children=r.get('child_exit_codes'),
                                evidence=evidence,guest=guest))
        summaries[stage.name]=dict(completed=len(data),classes={
            k:dict(total=len(v),rounds=sorted({r['rounds'] for r in v}),
                   results=dict(Counter(r['status'] for r in v)),
                   watchdog=dict(Counter(str(r.get('watchdog_status')) for r in v)))
            for k,v in sorted(classes.items())})
    root=Path(__file__).resolve().parents[1]
    frozen=json.loads((a.output/'frozen-build.json').read_text())
    unchanged=all(hashlib.sha256(Path(path).read_bytes()).hexdigest()==sha for path,sha in frozen.items())
    audit=dict(frozen_build_unchanged=unchanged,stages=summaries,details=details)
    (a.output/'retest-audit.json').write_text(json.dumps(audit,indent=2)+'\n')
    print(json.dumps(dict(frozen_build_unchanged=unchanged,stages=summaries),indent=2))


if __name__=='__main__': main()
