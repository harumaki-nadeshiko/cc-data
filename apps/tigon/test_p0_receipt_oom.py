"""Replay genuine run evidence through the OOM predicate; never edit original."""
from pathlib import Path
import json,copy,time
from business_acceptance import oom_gate
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
src=root/'build/tigon/a-p0-closure-sealed-20261124/regression32/result.json'
r=json.loads(src.read_text());samples=r['cgroup_memory_samples']
assert r['business_barrier_passed'] and oom_gate(samples)
results=[]
for case in ('oom','oom_kill','missing'):
 changed=copy.deepcopy(samples)
 if case=='missing':changed[-1]['memory.events']=None
 else:changed[-1]['memory.events'][case]=1
 assert not oom_gate(changed)
 results.append(dict(case=case,acceptance='FAIL',source='actual regression32 receipt with controlled memory evidence mutation'))
out=root/'build/tigon'/('a-p0-closure-oom-'+str(time.time_ns()));out.mkdir()
(out/'result.json').write_text(json.dumps(results,indent=2));print(out)
