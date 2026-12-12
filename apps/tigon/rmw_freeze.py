"""Freeze the simulator used for RMW validation without touching other builds."""
from pathlib import Path
import shutil
import hashlib
import json
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
out=root/'build/tigon/rmw-validation'
out.mkdir(exist_ok=False)
source=root/'build/tigon/isolated/gem5/build/ARM/gem5.opt'
shutil.copy2(source,out/'gem5.opt')
digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
assert digest(source)==digest(out/'gem5.opt')
(out/'freeze.json').write_text(json.dumps(dict(source=str(source),sha256=digest(out/'gem5.opt')),indent=2)+'\n')
print(out,digest(out/'gem5.opt'))
