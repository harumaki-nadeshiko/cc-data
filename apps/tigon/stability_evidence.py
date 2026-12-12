"""Summarize preserved release/hazard receipts, with no result relabelling."""
from pathlib import Path
import json,re,hashlib,difflib
import subprocess
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
out=root/'build/tigon/stability-study'
names=['sim-2n-1794272232455754068','sim-2n-1794273705344660047',
       'sim-2n-1794275286527610738','sim-2n-1794277120543369715',
       'sim-2n-1794279520622938403','sim-2n-1794279884502816003',
       'sim-2n-1794281875639890521','sim-2n-1794283963071970869',
       'sim-2n-1794285565098579331','sim-2n-1794289777752227259',
       'sim-2n-1794291788391706398']
runs={}
for name in names:
    folder=root/'build/tigon'/name
    receipt=json.loads((folder/'result.json').read_text())
    nodes={}
    for n in range(2):
        log=(folder/f'gem5-{n}.log').read_text(errors='replace')
        guest=(folder/f'node{n}/guest.log').read_text(errors='replace')
        wal=folder/f'wal{n}_group_commit.txt'
        ticks=re.findall(r'DSM SIM EXIT .*tick (\d+)',log)
        nodes[n]=dict(guest=guest,sim_seconds=[int(t)/1e12 for t in ticks],
            wal_bytes=wal.stat().st_size if wal.exists() else 0,
            failures=[s for s in log.splitlines() if any(x in s for x in ('panic:','event: SnpResp','Assertion','Program aborted'))],
            last_order=re.findall(r'\[ORDER-STATE\].*',log)[-1:])
    runs[name]=dict(receipt=receipt,nodes=nodes,
        actual_file_bytes=sum(f.stat().st_size for f in folder.rglob('*') if f.is_file()),
        full_order_files=len(list(folder.glob('order/*.oev.gz'))))
rel='src/mem/ruby/protocol/chi/CHI-cache-ports.sm'
before=(root/'apps/phase3/transparent/work/gem5'/rel).read_text().splitlines(True)
after=(root/'build/tigon/isolated/gem5'/rel).read_text().splitlines(True)
after=[l for l in after if '[P6-HAZARD-' not in l]
(out/'hazard-routing-minimal.patch').write_text(''.join(difflib.unified_diff(before,after,fromfile='a/'+rel,tofile='b/'+rel)))
diag=root/'build/tigon/sim-2n-1794281875639890521/node1/trace.log'
if diag.exists():
    with diag.open() as f: selected=''.join(l for l in f if 'P6-HAZARD' in l)
else:
    proc=subprocess.Popen(['zstd','-dc',str(diag)+'.zst'],stdout=subprocess.PIPE,text=True)
    selected=''.join(l for l in proc.stdout if 'P6-HAZARD' in l)
    assert proc.wait()==0
(out/'hazard-misroute.trace').write_text(selected)
(out/'summary.json').write_text(json.dumps(dict(runs=runs,cpuset='12-19',
    dyninst_assert_source_unchanged=True,debug_growth_root_cause='not established',
    release_before='one PASS and one CHI failure',release_hazard_after='three 8tx PASS samples',
    preserved_pass='protected-pass-1794285565098579331',
    evidence_policy='default stream-summary; full only --evidence or EP_ORDER_EVIDENCE=1'),indent=2)+'\n')
for name,row in runs.items():
    print(name,row['receipt']['passed'],row['receipt']['elapsed_seconds'],row['actual_file_bytes'],row['full_order_files'])
    for n,d in row['nodes'].items():print(n,d['sim_seconds'],d['wal_bytes'],[s for s in d['guest'].splitlines() if 'METADATA' in s or 'RING_FINAL' in s],d['failures'])
