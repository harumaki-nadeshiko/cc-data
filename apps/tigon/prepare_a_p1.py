from pathlib import Path
import shutil,os,json
assert Path('/.dockerenv').exists()
b=Path('/campaign');src=b/'a-ycsb-8n-diagnosis-20261124-r1';out=b/'a-p1-matrix-20261124';out.mkdir(exist_ok=False)
cases=[('tpcc',2,2,32,0),('tpcc',2,2,32,1),('ycsb',2,1,32,1),('ycsb',8,1,32,1),('ycsb',2,1,64,0),('ycsb',2,1,64,1)]
for i,(w,n,s,t,c) in enumerate(cases):
 label=f'a-p1-{w}-{n}n{s}s-{t}-on{c}';d=out/label;d.mkdir()
 for name in ('apps','configs','gem5'):shutil.copytree(src/name,d/name,copy_function=os.link)
 for name in ('run_sim.py','business_acceptance.py'):
  p=d/'apps/tigon'/name
  if p.exists():p.unlink()
  shutil.copy2(b/'a-p0-runner-20261124'/name,p)
 (d/'build/tigon').mkdir(parents=True)
 shutil.copytree(src/'build/bin',d/'build/bin',copy_function=os.link)
 shutil.copytree(src/'build/tigon/a06',d/'build/tigon/a06',copy_function=os.link)
 guest=b/'barrier-tpcc-v2.elf' if w=='tpcc' else src/'build/tigon/bench_ycsb.elf'
 shutil.copy2(guest,d/'build/tigon'/f'bench_{w}.elf')
 (d/'case.json').write_text(json.dumps(dict(label=label,workload=w,nodes=n,sockets=s,transactions=t,combine=c,cpuset=f'{i*16}-{i*16+15}',cap_gib=64)))
