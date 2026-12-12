from pathlib import Path
import json,shutil,hashlib
assert Path('/.dockerenv').exists()
b=Path('/campaign/a-p1-matrix-20261124');out=Path('/campaign/a-p0-p1-sealed-20261124');out.mkdir(exist_ok=False)
rows=[]
for j in sorted(p for p in b.iterdir() if p.is_dir()):
 r=next(j.glob('build/tigon/sim-*'));v=json.loads((r/'result.json').read_text());d=out/j.name;d.mkdir()
 shutil.copy2(j/'case.json',d/'case.json')
 for p in r.rglob('*'):
  if p.is_file() and (p.suffix in ('.json','.jsonl','.arrived') or p.name in ('guest.log','guest.err','release','processes-before.txt','processes-after.txt')):
   q=d/p.relative_to(r);q.parent.mkdir(parents=True,exist_ok=True);shutil.copy2(p,q)
 rows.append(dict(case=json.loads((j/'case.json').read_text()),status=v['status'],wall=v['elapsed_seconds'],
   barrier=v['barrier_nodes'],oom=v['oom_gate_passed'],rounds=v['cleanup_rounds'],stop=v['cleanup_stop_reason'],shutdown=v['post_barrier_node_shutdown'],
   peak=max(x['memory.peak'] or 0 for x in v['cgroup_memory_samples']),failures=v['pre_barrier_failures']))
(out/'summary.json').write_text(json.dumps(rows,indent=2))
h={str(p.relative_to(out)):hashlib.sha256(p.read_bytes()).hexdigest() for p in out.rglob('*') if p.is_file()}
(out/'sha256.json').write_text(json.dumps(h,indent=2));print(out,len(h));print(json.dumps(rows,indent=2))
