#!/usr/bin/env python3
"""Additional real token cancellation negatives, outside the 1344-run matrix."""
from pathlib import Path
import argparse
import time
import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as matrix

def main():
    assert Path('/.dockerenv').exists()
    output=frozen.ROOT/'logs/patch-combo-20261029/token-negative'
    output.mkdir(exist_ok=False)
    items=[]
    for tc in (250,251,252):
        item=dict(tc=tc,topo='2n1s',arm='optimized',entry='llsc',seed=101,
                  rounds=3,threads=1,group='negative',stage='regression',
                  cpu_model='timing',cluster='negative',single_lifecycle=False,
                  llsc_mode='token',contract='token-cancel-safety',
                  item_id='negative-tc%d-token'%tc,index=len(items),shard=0,
                  workload='build/m1/workloads/tc%d_2n1s.elf'%tc)
        item.update(matrix.legacy.resources(item));item.update(matrix.freeze_deadline(item))
        items.append(item)
    names=['build/ARM/gem5.opt']+['build/bin/'+n for n in ('ubio','networksim','barrier_manager')]
    names+= [i['workload'] for i in items]
    artifacts={n:frozen.sha256(frozen.ROOT/n) for n in names}
    epoch=dict(status='PASS',artifacts=artifacts,identity=dict(
        source_sha256=frozen.source_snapshot()['sha256'],binary_sha256=frozen.digest_json(artifacts),
        model_sha256='not-required'))
    guard=frozen.FrozenArtifacts(epoch)
    items=matrix.bind_identity(items,epoch)
    frozen.write_json(output/'manifest.json',items)
    results=[]
    for item in items:
        row=matrix.execute(item,argparse.Namespace(),output,guard)
        results.append(row);frozen.write_json(output/'results.json',results)
        print(row['item_id'],row['status'],row['reason'],flush=True)
    return 0 if all(r['status']=='PASS' for r in results) else 1

if __name__=='__main__':raise SystemExit(main())
