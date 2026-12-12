from pathlib import Path
import json,hashlib,shutil,re
assert Path('/.dockerenv').exists()
b=Path('/campaign');campaign=b/'p1-s05-campaign-20261124';out=b/'p1-s05-sealed-20261124';out.mkdir(exist_ok=False)
rows=json.loads((campaign/'complete.json').read_text());summary=[]
for p in campaign.glob('*.json*'):shutil.copy2(p,out/p.name)
for row in rows:
    job=campaign/row['label'];run=b/row['run'];d=json.loads((run/'result.json').read_text());dest=out/row['label'];dest.mkdir()
    shutil.copy2(job/'launch-receipt.json',dest/'launch-receipt.json')
    for p in run.rglob('*'):
        if p.is_file() and (p.suffix in ('.json','.jsonl','.arrived') or p.name in ('guest.log','guest.err','release','processes-before.txt','processes-after.txt')):
            q=dest/p.relative_to(run);q.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,q)
    snap=run/'responsibility-snapshots';files=list(snap.glob('*.jsonl'));missing=[];errors=[];truncated=0
    # EP is node-wide. Adapter and Host service state are per socket plane.
    for role in ('ep','adapter','host','h64','metarnf','ha'):
        for node in range(row['nodes']):
            sockets=(0,) if role=='ep' else range(row['sockets'])
            for socket in sockets:
                for stage in ('barrier','final'):
                    name=f'snapshot-{role}-{node}-{socket}-{stage}.jsonl'
                    if not (snap/name).exists():missing.append(name)
    for p in files:
        try:
            records=[json.loads(l) for l in p.read_text().splitlines()]
            assert records and records[0]['record']=='capture' and 'wall_us' in records[0] and 'tick' in records[0]
            for x in records:
                if 'truncated' in x:
                    assert x['total']==x['emitted']+x['truncated'] and x['truncated']>=0
                    truncated+=x['truncated']
        except (ValueError,KeyError,AssertionError) as e:errors.append(dict(file=p.name,error=repr(e)))
    commits={}
    for p in run.glob('node*/guest.log'):
        seq=[int(x) for x in re.findall(r'P6 TXN .*committed=(\d+)',p.read_text())]
        commits[p.parent.name]=seq[-1] if seq else 0
        if seq!=list(range(1,row['transactions']+1)):errors.append(dict(file=str(p),error='commit_sequence'))
    expected=row['sha256'];actual=d['sha256']
    assert actual['build/tigon/candidate/ubio']==expected['ubio']
    assert actual['build/tigon/candidate/gem5.fast']==expected['gem5.fast']
    assert actual[f"build/tigon/bench_{row['workload']}.elf"]==expected['guest']
    samples=d['cgroup_memory_samples'];oom_events=[s['memory.events'] for s in samples]
    oom_ok=all(e is not None and e.get('oom',0)==0 and e.get('oom_kill',0)==0 for e in oom_events)
    summary.append(dict(label=row['label'],workload=row['workload'],transactions=row['transactions'],combine=row['combine'],cpuset=row['cpuset'],commits=commits,
        barrier=d['barrier_nodes'],business_barrier_passed=d['business_barrier_passed'],status=d['status'],wall=d['elapsed_seconds'],shutdown=d['post_barrier_status'],
        rounds=d['cleanup_rounds'],stop_reason=d['cleanup_stop_reason'],oom_gate=d['oom_gate_passed'] and oom_ok,
        peak_bytes=max(s['memory.peak'] or 0 for s in samples),snapshot_files=len(files),snapshot_bytes=sum(p.stat().st_size for p in files),
        snapshot_missing=missing,snapshot_errors=errors,truncated=truncated,snapshot_verified=not missing and not errors,
        exits=d['exits_before_cleanup'],global_drained={n:v.get('global_drained',False) for n,v in d['drain_metrics'].items()},
        order_drained={n:d['checks'][n]['order_drained'] for n in map(str,range(row['nodes']))},sha256=expected))
(out/'verification-summary.json').write_text(json.dumps(summary,indent=2)+'\n')
h={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
(out/'sha256.json').write_text(json.dumps(h,indent=2)+'\n');print(out,len(h));print(json.dumps(summary,indent=2))
