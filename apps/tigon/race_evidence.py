"""Collect trace-anchored race/drain evidence; receipts remain immutable."""
from pathlib import Path
import hashlib
import json
import re
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
out=root/'build/tigon'
names=['sim-1n-1794161893706201438','sim-1n-1794162243490494708',
       'sim-1n-1794163047219412315','sim-1n-1794164766810169906',
       'sim-2n-1794164480273098766','sim-2n-1794164628633832653',
       'sim-2n-1794166834973931520','sim-1n-1794167035666579281',
       'sim-1n-1794168110898512581','sim-1n-1794168950682495974',
       'sim-2n-1794169193214309158','sim-1n-1794169611242304879',
       'sim-2n-1794170273286114837','sim-2n-1794171229387285701',
       'sim-2n-1794171322460272171','sim-1n-1794171650134325945',
       'sim-2n-1794171866710596359']
rows={}
for name in names:
    folder=out/name
    r=json.loads((folder/'result.json').read_text())
    nodes={}
    for n in range(r['nodes']):
        log=(folder/f'gem5-{n}.log').read_text(errors='replace')
        err=(folder/f'node{n}/guest.err').read_text(errors='replace')
        guest=(folder/f'node{n}/guest.log').read_text(errors='replace')
        states=re.findall(r'\[ORDER-STATE\].*',log)
        ticks=re.findall(r'DSM SIM EXIT .*tick (\d+)',log)
        wal=folder/f'wal{n}_group_commit.txt'
        nodes[n]=dict(ticks=ticks, sim_seconds=[int(t)/1e12 for t in ticks],
            final_order=states[-1] if states else None,
            wal_bytes=wal.stat().st_size if wal.exists() else 0,
            consistency=err.count('TPC-C consistency check passed!'),
            transactions=[s for s in guest.splitlines() if 'P6 TXN' in s or 'P6 LATCH' in s])
    rows[name]=dict(receipt_passed=r['passed'],wall_seconds=r['elapsed_seconds'],
        checks=r['checks'],exits=r['exits_before_cleanup'],nodes=nodes,sha256=r['sha256'],commands=r['commands'])
traces={}
for label,name in [('before','sim-1n-1794164766810169906'),('candidate','sim-1n-1794167035666579281')]:
    path=out/name/'node0/trace.log'
    selected=[line for line in path.open() if '897b40' in line]
    dest=out/f'chi-897b40-{label}.trace'
    dest.write_text(''.join(selected))
    traces[label]=str(dest.relative_to(root))
baseline=root/'apps/phase3/transparent/work/gem5'
isolated=out/'isolated/gem5'
changed=[]
for f in (baseline/'src').rglob('*'):
    if f.is_file():
        other=isolated/f.relative_to(baseline)
        if not other.exists() or hashlib.sha256(f.read_bytes()).digest()!=hashlib.sha256(other.read_bytes()).digest():
            changed.append(str(f.relative_to(baseline)))
summary=dict(runs=rows,traces=traces,isolated_source_changes=changed,
    all_issues_resolved=False,phase12_modified=False,o3_modified=False,
    candidate='apps/tigon/chi_stale_copyback_candidate.patch')
(out/'race-drain-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
for name,r in rows.items():print(name,r['receipt_passed'],r['wall_seconds'],r['nodes'])
print('isolated changes:',changed)
