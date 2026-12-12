"""Verify the end-barrier rerun. Docker-only; reads sealed raw run directories."""
from pathlib import Path
import glob, hashlib, json, os, re, sys
assert Path('/.dockerenv').exists(), 'Docker required'
ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'build/tigon/endbarrier-sealed-20261129';OUT.mkdir(parents=True,exist_ok=True)

cases=[
 ('e1a','tpcc',2,2,32,0),
 ('e1b','ycsb',2,1,64,0),
 ('e1c','ycsb',8,1,32,1),
 ('e2a','tpcc',2,2,32,1),
 ('e2b','ycsb',2,1,32,1),
 ('e2c','ycsb',2,1,64,1),
]
def run_dir(label):
    ds=list((ROOT/'build/tigon'/label).glob('sim-*'))
    assert len(ds)==1,(label,ds)
    return ds[0]
def expected_snapshots(nodes,sockets):
    out=[]
    for node in range(nodes):
        for role in ('ep','adapter','host','h64','metarnf','ha'):
            for sock in ((0,) if role=='ep' else range(sockets)):
                for stage in ('barrier','final'):
                    out.append(f'snapshot-{role}-{node}-{sock}-{stage}.jsonl')
    return out
def check_snapshot_files(run):
    snap=run/'responsibility-snapshots'
    files=list(snap.glob('*.jsonl'))
    for p in files:
        rows=[json.loads(l) for l in p.read_text().splitlines()]
        assert rows and rows[0].get('record')=='capture',p
        assert rows[0].get('atomic_barrier_cut') is False,p
        for row in rows:
            if 'truncated' in row:
                assert row['total']==row['emitted']+row['truncated'],(p,row)
    return files
summary=[]
for label,wl,nodes,sockets,tx,comb in cases:
    run=run_dir(label);d=json.loads((run/'result.json').read_text())
    assert d['status']=='BUSINESS_BARRIER_PASS',label
    assert d['passed'] and d['business_barrier_passed'],label
    assert d['barrier_reached'] and d['barrier_released'],label
    assert d['barrier_nodes']==list(range(nodes)),(label,d['barrier_nodes'])
    assert d['barrier_released_nodes']==list(range(nodes)),(label,d['barrier_released_nodes'])
    assert d['pre_barrier_failures']==[],(label,d['pre_barrier_failures'])
    assert d['oom_gate_passed'],label
    assert d['post_barrier_status']=='NATURAL_EXIT',label
    files=check_snapshot_files(run); names={p.name for p in files}
    exp=expected_snapshots(nodes,sockets); missing=[x for x in exp if x not in names]
    assert not missing,(label,missing)
    assert not list(run.glob('business-barrier/node*.arrived')),label
    assert not list(run.glob('responsibility-snapshots/snapshot.request-*')),label
    commits=sum(len(re.findall(r'P6 TXN ', (run/f'node{n}'/'guest.log').read_text())) for n in range(nodes))
    assert commits==nodes*tx,(label,commits,nodes*tx)
    summary.append(dict(label=label,workload=wl,nodes=nodes,sockets=sockets,transactions=tx,combine=comb,
        status=d['status'],wall=d['elapsed_seconds'],commits=commits,barrier=d['barrier_nodes'],
        barrier_released=d['barrier_released_nodes'],snapshot_files=len(files),snapshot_expected=len(exp),
        post_barrier_status=d['post_barrier_status'],oom_gate=d['oom_gate_passed'],
        result_sha256=hashlib.sha256((run/'result.json').read_bytes()).hexdigest()))

# P0 fault injection: barrier snapshots are local; final may be absent on node shutdown.
r=run_dir('p0f2');d=json.loads((r/'result.json').read_text())
assert d['status']=='BUSINESS_BARRIER_PASS' and d['test_post_barrier_read_hit'] and d['post_barrier_status']=='POST_BARRIER_NODE_SHUTDOWN'
assert d['barrier_reached'] and d['barrier_released'] and d['pre_barrier_failures']==[]
files=check_snapshot_files(r); names={p.name for p in files}
for n in (0,1):
    for role in ('ep','adapter','host','h64','metarnf','ha'):
        assert f'snapshot-{role}-{n}-0-barrier.jsonl' in names,(n,role)
fault=ROOT/'post-barrier-fault.jsonl'
assert fault.exists()
fault_rows=[json.loads(l) for l in fault.read_text().splitlines()]
assert fault_rows and all(x['pa']=='0x17fff000' and x['kind']=='ReadReq' for x in fault_rows)
assert d['post_barrier_outstanding'], 'fault records not in receipt'

# P0 natural-exit regression.
r2=run_dir('p0r');d2=json.loads((r2/'result.json').read_text())
assert d2['status']=='BUSINESS_BARRIER_PASS' and d2['post_barrier_status']=='NATURAL_EXIT'
assert d2['barrier_reached'] and d2['barrier_released'] and d2['pre_barrier_failures']==[]
assert d2['test_post_barrier_read_hit'] is False
files2=check_snapshot_files(r2);names2={p.name for p in files2}
for n in (0,1):
    for role in ('ep','adapter','host','h64','metarnf','ha'):
        for stage in ('barrier','final'):
            assert f'snapshot-{role}-{n}-0-{stage}.jsonl' in names2,(n,role,stage)

result=dict(status='PASS',candidate='a-endbarrier-20261129',
    ubio_sha256=hashlib.sha256((ROOT/'build/tigon/existing-sharer-ru-20261113/a-endbarrier-20261129/ubio').read_bytes()).hexdigest(),
    gem5_sha256=hashlib.sha256((ROOT/'build/tigon/existing-sharer-ru-20261113/a-endbarrier-20261129/gem5.fast').read_bytes()).hexdigest(),
    tpcc_guest_sha256=hashlib.sha256((ROOT/'build/tigon/endbarrier-tpcc-20261129/bench_tpcc.elf').read_bytes()).hexdigest(),
    ycsb_guest_sha256=hashlib.sha256((ROOT/'build/tigon/endbarrier-ycsb-20261129/bench_ycsb.elf').read_bytes()).hexdigest(),
    barrier='SyncWaitManager.then(BarrierReached->BarrierRelease); runner observes guest markers only',
    p1=summary,
    p0=dict(fault2=dict(status=d['status'],wall=d['elapsed_seconds'],fault_records=len(fault_rows),snapshot_files=len(files),post_barrier_status=d['post_barrier_status']),
            regression32=dict(status=d2['status'],wall=d2['elapsed_seconds'],snapshot_files=len(files2),post_barrier_status=d2['post_barrier_status'])))
(OUT/'summary.json').write_text(json.dumps(result,indent=2)+'\n')
print(json.dumps(result,indent=2))
