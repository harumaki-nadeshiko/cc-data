"""Docker-only bounded policy regression receipt; not an E2E acceptance gate."""
from pathlib import Path
import subprocess
import hashlib
import json
import time
assert Path('/.dockerenv').exists(), 'Docker required'
root=Path(__file__).resolve().parents[2]
out=root/'build/tigon'/('bounded-quiesce-policy-'+str(time.time_ns()))
out.mkdir(exist_ok=False)
cmd=['g++','-std=c++17','-O2','-Wall','-Wextra','-I'+str(root),
     str(root/'tools/bounded_quiesce_reference_test.cc'),'-o',str(out/'test')]
(out/'command.json').write_text(json.dumps(cmd,indent=2))
with (out/'build.log').open('w') as log:
    subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,check=True)
with (out/'test.log').open('w') as log:
    result=subprocess.run([str(out/'test')],stdout=log,stderr=subprocess.STDOUT)
inputs=['protocol/BoundedQuiesce.hh','protocol/QuiesceIdentity.hh',
        'tools/bounded_quiesce_reference_test.cc']
(out/'receipt.json').write_text(json.dumps(dict(
    scope='policy-only; not integrated; no claim of old-fail/new-pass or drain repair',
    returncode=result.returncode,
    sha256={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in inputs}),indent=2))
print(out)
raise SystemExit(result.returncode)
