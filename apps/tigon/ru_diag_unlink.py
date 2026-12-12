"""Repair hardlink-shared runner content and isolate the diagnostic variant."""
from pathlib import Path
import hashlib
import json

assert Path('/.dockerenv').exists()
base=Path('/campaign');job=base/'jobs/diagnose09-off64-gdb-v1'
p=job/'apps/tigon/run_sim.py';original=p.with_suffix('.py.pre-diagnostic').read_bytes();modified=p.read_bytes()
assert b'--listener-mode=on' in modified and b'--listener-mode=on' not in original
shared_inode=p.stat().st_ino
# Restore shared inode byte-for-byte, then atomically replace ONLY diagnostic path.
p.write_bytes(original)
tmp=p.with_suffix('.isolated.tmp');tmp.write_bytes(modified);tmp.replace(p)
(job/'hardlink-repair.json').write_text(json.dumps(dict(shared_inode=shared_inode,restored_sha=hashlib.sha256(original).hexdigest(),diagnostic_sha=hashlib.sha256(modified).hexdigest(),
    shared_input_restored=(base/'matrix09-inputs/apps/tigon/run_sim.py').read_bytes()==original),indent=2)+'\n')
assert (base/'matrix09-inputs/apps/tigon/run_sim.py').read_bytes()==original
