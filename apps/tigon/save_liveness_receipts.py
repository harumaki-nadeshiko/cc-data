"""Archive this diagnostic iteration without overwriting earlier evidence."""
from pathlib import Path
import hashlib
import json
import shutil
assert Path('/.dockerenv').exists(), 'Docker required'
root=Path(__file__).resolve().parents[2]
out=root/'build/tigon/existing-sharer-ru-20261113/systematic-review-20261122-receipts'
out.mkdir(exist_ok=False)
for name in ('p6-turn-old.log','p6-turn-owner-v2.log','p6-turn-owner-v3.log',
             'p6-turn-owner-v4.log','p6-turn-owner-v5.log','p6-turn-owner-v6.log',
             'p6-turn-owner-v7.log','p6-dsm-drain-old.log',
             'p6-liveness-systematic-units.log','p6-liveness-systematic-units-final.log',
             'p6-systematic-build-a01.log','p6-systematic-build-a02.log',
             'p6-systematic-build-a03.log','p6-systematic-build-a04.log'):
    source=Path('/tmp')/name
    if source.exists(): shutil.copy2(source,out/name)
files=['modules/ubiomodule/UBCCController.cc','modules/ubiomodule/UBCCController.hh',
       'modules/ubiomodule/ubio_main.cc','protocol/AtomicLiveness.hh',
       'protocol/AtomicReplay.hh','tools/atomic_turn_owner_test.cc',
       'tools/dsm_drain_liveness_test.cc','tools/pdes_idle_liveness_test.cc']
hashes={}
for name in files:
    src=root/name; dst=out/'source'/name; dst.parent.mkdir(parents=True,exist_ok=True)
    shutil.copy2(src,dst); hashes[name]=hashlib.sha256(src.read_bytes()).hexdigest()
(out/'source-sha256.json').write_text(json.dumps(hashes,indent=2)+'\n')
print(out)
