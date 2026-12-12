"""Freeze current transport guest and simulator inputs, Docker only."""
from pathlib import Path
import hashlib,json,shutil,os
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
out=root/'build/tigon/stability-study'
out.mkdir(exist_ok=False)
inputs={}
for src,dst in [('build/tigon/bench_ycsb.elf','bench_ycsb.elf'),
                ('build/tigon/bench_tpcc.elf','bench_tpcc.elf'),
                ('build/tigon/rmw-validation/gem5.opt','gem5-debug.opt')]:
    path=root/src
    shutil.copy2(path,out/dst)
    inputs[src]=dict(frozen=dst,sha256=hashlib.sha256(path.read_bytes()).hexdigest())
for name in ['platform.h','platform.cc','ring_overlay.py','prepare.py','sim_config.py']:
    p=root/'apps/tigon'/name
    inputs[str(p.relative_to(root))]=dict(sha256=hashlib.sha256(p.read_bytes()).hexdigest())
inputs['allowed_cpus']=sorted(os.sched_getaffinity(0))
(out/'inputs.json').write_text(json.dumps(inputs,indent=2)+'\n')
print(json.dumps(inputs,indent=2))
