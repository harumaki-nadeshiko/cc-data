from pathlib import Path
import shutil,os,json
assert Path('/.dockerenv').exists()
b=Path('/campaign');source=b/'business-barrier-8n-off-v2-20261124'
out=b/'business-barrier-matrix-20261124';out.mkdir(exist_ok=False)
cases=[('tpcc',8,1),('tpcc',2,0),('tpcc',2,1),('tpcc',4,0),('tpcc',4,1),('ycsb',2,0),('ycsb',8,0)]
for index,(workload,nodes,combine) in enumerate(cases):
 label=f'a-barrier-{workload}-{nodes}n-on{combine}';d=out/label;d.mkdir()
 for n in ('apps','configs','gem5'):shutil.copytree(source/n,d/n,copy_function=os.link)
 (d/'build/tigon').mkdir(parents=True)
 shutil.copytree(source/'build/bin',d/'build/bin',copy_function=os.link)
 shutil.copytree(source/'build/tigon/a06',d/'build/tigon/a06',copy_function=os.link)
 guest=b/'barrier-tpcc-v2.elf' if workload=='tpcc' else b/'business-barrier-ycsb-20261124/bench_ycsb.elf'
 shutil.copy2(guest,d/'build/tigon'/('bench_'+workload+'.elf'))
 (d/'case.json').write_text(json.dumps(dict(label=label,workload=workload,nodes=nodes,combine=combine,index=index)))
