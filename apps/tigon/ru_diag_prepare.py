"""Create an isolated runner with debugger listeners; frozen binaries untouched."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess

assert Path('/.dockerenv').exists(), 'Docker required'
p=argparse.ArgumentParser();p.add_argument('root',type=Path);a=p.parse_args()
root=a.root
runner=root/'apps/tigon/run_sim.py';original=runner.read_text()
anchor="[gem5, '--outdir='+str(out/('node%d'%n))]"
if anchor not in original:
    raise RuntimeError('runner launch anchor changed')
changed=original.replace(anchor,"[gem5, '--listener-mode=on', '--remote-gdb-port='+str(7100+n), '--outdir='+str(out/('node%d'%n))]")
before=runner.with_suffix('.py.pre-diagnostic');before.write_text(original)
temp=runner.with_suffix('.diagnostic.tmp');temp.write_text(changed);temp.replace(runner)
patch=subprocess.run(['diff','-u','--label','a/apps/tigon/run_sim.py','--label','b/apps/tigon/run_sim.py',str(before),str(runner)],text=True,capture_output=True)
(root/'diagnostic-listener.patch').write_text(patch.stdout)
(root/'diagnostic-manifest.json').write_text(json.dumps(dict(before=hashlib.sha256(original.encode()).hexdigest(),after=hashlib.sha256(changed.encode()).hexdigest(),
    apply='patch -p1 < diagnostic-listener.patch',revert='patch -R -p1 < diagnostic-listener.patch',change='only debugger listener; no protocol or guest changes'),indent=2)+'\n')
