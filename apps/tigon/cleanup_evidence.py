"""Immutable receipt/control-message extraction for forced-remote cleanup."""
from pathlib import Path
import json,re,hashlib
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
out=root/'build/tigon/cleanup-study'
out.mkdir(exist_ok=True)
names=['sim-2n-1794225952472483143','sim-2n-1794230707218847149',
       'sim-2n-1794231847466499876','sim-2n-1794236115891533493',
       'sim-2n-1794237209429880987','sim-2n-1794237988233806582',
       'sim-2n-1794239067514819412','sim-2n-1794239200562524368',
       'sim-2n-1794239977891085765','sim-2n-1794240954297874581',
       'sim-2n-1794242005748028395','sim-2n-1794242885582381832',
       'sim-2n-1794243437246583794']
runs={}
for name in names:
    folder=root/'build/tigon'/name
    receipt=json.loads((folder/'result.json').read_text())
    nodes={}
    for n in range(2):
        guest=(folder/f'node{n}/guest.log').read_text(errors='replace')
        err=(folder/f'node{n}/guest.err').read_text(errors='replace')
        log=(folder/f'gem5-{n}.log').read_text(errors='replace')
        wal=folder/f'wal{n}_group_commit.txt'
        nodes[n]=dict(guest=guest,wal_bytes=wal.stat().st_size if wal.exists() else 0,
            controls=[s for s in err.splitlines() if 'P6 MSG' in s and ('type=0 ' in s or 'type=1 ' in s or 'type=2 ' in s or 'type=3 ' in s or 'CONSUMED' in s)],
            snapshots=[s for s in err.splitlines() if 'P6 RING ' in s or 'P6 SLOT ' in s],
            exit=[s for s in log.splitlines() if 'DSM SIM EXIT' in s],
            final_order=re.findall(r'\[ORDER-STATE\].*',log)[-1:],
            failures=[s for s in log.splitlines() if 'panic:' in s or 'Assertion' in s or 'event: SnpResp_I' in s])
    runs[name]=dict(receipt=receipt,nodes=nodes)
summary=dict(runs=runs,fix='ring cache-line separation plus token exchange ready/head; no metadata/drain change',
    limits='Not all historical cleanup failures have complete ring snapshots; 8-txn run fails DynInst limit, stability not fully closed')
(out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
for name,row in runs.items():
    print(name,row['receipt']['passed'],row['receipt']['elapsed_seconds'])
    for n,data in row['nodes'].items():
        print(n,'WAL',data['wal_bytes'],data['controls'],data['exit'],data['failures'])
