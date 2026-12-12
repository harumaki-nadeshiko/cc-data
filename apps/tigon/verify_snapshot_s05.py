"""Final s05 consistency gate. Docker only; sealed input is never rewritten."""
from pathlib import Path
import hashlib,json,shutil
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
b=root/'build/tigon/a-snapshot-s05-sealed-20261124'
hashes=json.loads((b/'sha256.json').read_text())
assert all(hashlib.sha256((b/p).read_bytes()).hexdigest()==v for p,v in hashes.items())
out=b/'validation';out.mkdir(exist_ok=False)
results=[]
for label in ('reg32-s05','fault2-s05'):
    d=json.loads((b/label/'result.json').read_text())
    assert d['status']=='BUSINESS_BARRIER_PASS' and d['oom_gate_passed']
    assert not d['pre_barrier_failures']
    paths=list((b/label/'responsibility-snapshots').glob('*.jsonl'))
    for role in ('ep','adapter','host','h64','metarnf','ha'):
        for node in (0,1):
            for stage in ('barrier','final'):
                assert (b/label/'responsibility-snapshots'/f'snapshot-{role}-{node}-0-{stage}.jsonl').exists()
    found=[]
    for p in paths:
        rows=[json.loads(l) for l in p.read_text().splitlines()]
        assert rows[0]['record']=='capture' and rows[0]['atomic_barrier_cut'] is False
        assert 'wall_us' in rows[0] and 'tick' in rows[0]
        for row in rows:
            if 'truncated' in row:
                assert row['total']==row['emitted']+row['truncated']
            if row.get('kind')=='ReadReq' and row.get('pa')==0x17fff000:
                assert all(k in row for k in ('reqId','owner','phase','home','requester'))
                found.append(row)
    if label=='fault2-s05':
        assert found and d['post_barrier_node_shutdown']
        assert d['checks']['0']['global_drained'] is False
    else:
        assert not found and not d['post_barrier_node_shutdown']
    results.append(dict(label=label,files=len(paths),bytes=sum(p.stat().st_size for p in paths),
                        injected_read=found,status=d['status'],wall=d['elapsed_seconds']))
fixture=Path('/tmp/snapshot-ha-test-0-0-barrier.jsonl')
rows=[json.loads(l) for l in fixture.read_text().splitlines()]
summaries=[r for r in rows if 'total' in r]
assert len(summaries)==7 and all(r['total']==r['emitted']==1 and r['truncated']==0 for r in summaries)
assert all(r['reqId']==42 for r in rows if 'total' not in r)
shutil.copy2(fixture,out/'ha-nonempty.jsonl')
candidate=root/'build/tigon/existing-sharer-ru-20261113/a-snapshot-20261124-s05'
manifest=json.loads((candidate/'manifest.json').read_text())
source='modules/ubiomodule/ubio_main.cc'
assert hashlib.sha256((root/source).read_bytes()).hexdigest()==manifest[source]
for name in ('manifest.json','ubio-build.log','gem5-build.log'):
    shutil.copy2(candidate/name,out/name)
shutil.copy2(root/'apps/tigon/build_ru_candidate.py',out/'build_ru_candidate.py')
shutil.copy2(root/'tools/ha_snapshot_nonempty_test.cc',out/'ha_snapshot_nonempty_test.cc')
(out/'result.json').write_text(json.dumps(dict(status='PASS',source_matches_candidate=True,
    build_command='docker exec p6-tigon-20261108 python3 apps/tigon/build_ru_candidate.py --name a-snapshot-20261124-s05 --jobs 4',
    fixture_command='g++ -std=c++17 -O2 -ffunction-sections -fdata-sections -I/work -I/work/modules/ubiomodule -I/work/modules/ubiomodule/mem/ruby -I/work/thirdparty/zeromq/include tools/ha_snapshot_nonempty_test.cc modules/hamodule/HAController.cc modules/hamodule/FlatBitmapDirectory.cc modules/ubiomodule/NodeAddressMap.cc framework/Log.cc -Wl,--gc-sections -o /tmp/ha_snapshot_s05; P6_SNAPSHOT_DIR=/tmp /tmp/ha_snapshot_s05',
    sealed_verified=len(hashes),ha_nonempty_collections=7,runs=results),indent=2))
(out/'sha256.json').write_text(json.dumps({str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.iterdir() if p.is_file()},indent=2))
print(json.dumps(results,indent=2));print('s05 final consistency gate PASS')
