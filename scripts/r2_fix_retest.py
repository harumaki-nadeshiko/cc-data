#!/usr/bin/env python3
"""Frozen-build targeted retest, never the full R2 Cartesian matrix (Docker only)."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import run_se_atomic_matrix as matrix


def spec(tc, arm, entry, topo, rounds, mode=None, group='regression', variant=''):
    item=dict(tc=tc,arm=arm,entry=entry,topo=topo,rounds=rounds,seed=101,
              threads=1,group=group,variant=variant)
    if mode: item['llsc_mode']=mode
    item.update(matrix.item_contract(item))
    item['item_id']=matrix.item_id(item)
    return item


def original(rounds):
    arms=('vanilla','optimized','ha-vi')
    result=[]
    for tc in (246,248):
        for arm in arms:
            for entry in ('lse','llsc'):
                result.append(spec(tc,arm,entry,'2n2s',rounds,group='E'))
    for tc in (250,251,252,253):
        for arm in arms:
            result.append(spec(tc,arm,'llsc','2n1s',rounds,'token',group='F'))
    result.append(spec(250,'ha-vi','lse','2n1s',rounds,'legacy',group='F'))
    for arm in arms:
        for entry in ('lse','llsc'):
            result.append(spec(255,arm,entry,'8n1s',rounds,
                               'token' if entry=='llsc' else 'legacy',group='G'))
    for arm in arms[:2]: result.append(spec(249,arm,'llsc','2n1s',rounds,'token',group='H'))
    assert len(result)==33
    return result


def corrected(rounds):
    result=[]
    for old in original(rounds):
        if old['contract']!='token-cancel-safety': continue
        new=dict(old,llsc_mode='legacy',contract='legacy-cache-invalidation',variant='-corrected-legacy')
        new['old_item_id']=old['item_id']; new['item_id']=matrix.item_id(new)
        result.append(new)
    assert len(result)==12
    return result


def gate(rounds):
    result=[]
    for arm in ('vanilla','optimized','ha-vi'):
        for tc in (249,253):
            for mode in ('legacy','token'):
                result.append(spec(tc,arm,'lse' if mode=='legacy' else 'llsc','2n1s',rounds,mode))
        for tc in (250,251,252,255):
            result.append(spec(tc,arm,'lse','8n1s' if tc==255 else '2n1s',rounds,'legacy'))
        for tc in (241,242):
            for topo in ('2n1s','8n1s'):
                result.append(spec(tc,arm,'llsc',topo,rounds,'token'))
        for topo in ('2n1s','2n2s'):
            for entry in ('lse','llsc'):
                result.append(spec(246,arm,entry,topo,rounds))
    return result


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--output',type=Path,required=True)
    p.add_argument('--smoke',action='store_true')
    p.add_argument('--jobs',type=int,default=36)
    p.add_argument('--slots',type=int,default=450)
    p.add_argument('--ram-gib',type=int,default=700)
    a=p.parse_args()
    if not Path('/.dockerenv').exists(): p.error('Docker ubcc-dev:ubuntu20.04 required')
    a.output.mkdir(parents=True,exist_ok=True)
    frozen={str(f):matrix.sha256(f) for f in (ROOT/'build/ARM/gem5.opt',ROOT/'build/bin/ubio',ROOT/'build/bin/networksim')}
    (a.output/'frozen-build.json').write_text(json.dumps(frozen,indent=2)+'\n')
    if a.smoke:
        smoke=[spec(246,'optimized',entry,'2n2s',50) for entry in ('lse','llsc')]
        smoke += [spec(tc,'ha-vi','lse','8n1s' if tc==255 else '2n1s',r,'legacy')
                  for tc in (250,255) for r in (1,3)]
        # Keep identities distinct when the same case is run at R=1 and R=3.
        for item in smoke:
            item['variant']='-r'+str(item['rounds']); item['item_id']=matrix.item_id(item)
        for tc in (249,253):
            for arm in ('vanilla','optimized','ha-vi'):
                for mode in ('legacy','token'):
                    for r in (1,3):
                        smoke.append(spec(tc,arm,'lse' if mode=='legacy' else 'llsc',
                                          '2n1s',r,mode,variant='-r'+str(r)))
        stages=[('smoke',smoke)]
    else:
        stages=[('original-50',original(50)),('corrected-50',corrected(50)),
                ('original-200',original(200)),('corrected-200',corrected(200)),
                ('gate-1000-a',gate(1000)),('gate-1000-b',gate(1000))]
        # First-round evidence and four-thread continuation/fairness regression.
        extra=[spec(255,arm,'lse','8n1s',1,'legacy',variant='-first-pair')
               for arm in ('vanilla','optimized','ha-vi')]
        for arm in ('vanilla','optimized','ha-vi'):
            for tc in (241,242,246,248):
                for topo in (('2n1s','8n1s') if tc in (241,242) else ('2n1s','2n2s')):
                    item=spec(tc,arm,'llsc',topo,200,'token',variant='-four-thread')
                    item['threads']=4; item['item_id']=matrix.item_id(item); extra.append(item)
        stages.append(('targeted-200',extra))
    summary={}
    for name,items in stages:
        source=a.output/(name+'-items.json')
        source.write_text(json.dumps(items,indent=2)+'\n')
        output=a.output/name
        cmd=[sys.executable,str(ROOT/'scripts/run_se_atomic_matrix.py'),'--items-file',str(source),
             '--output',str(output),'--jobs',str(a.jobs),'--slots',str(a.slots),'--ram-gib',str(a.ram_gib),
             '--timeout','7200','--run-prefix',name,'--expected-gem5-sha256',frozen[str(ROOT/'build/ARM/gem5.opt')]]
        print('[RETEST-STAGE] '+name+' items='+str(len(items)),flush=True)
        with (a.output/(name+'.log')).open('w') as log:
            code=subprocess.call(cmd,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
        summary[name]=dict(exit_code=code)
        if (output/'summary.json').exists(): summary[name].update(json.loads((output/'summary.json').read_text()))
        (a.output/'campaign-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
        print(json.dumps({name:summary[name]},ensure_ascii=False),flush=True)
        if any(matrix.sha256(f)!=sha for f,sha in frozen.items()): raise RuntimeError('frozen build changed')
    return int(any(s['exit_code'] for s in summary.values()))


if __name__=='__main__': sys.exit(main())
