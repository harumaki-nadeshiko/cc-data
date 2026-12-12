#!/usr/bin/env python3
"""Build only the minimal SE owner fix in the isolated P5 tree; preserve P1/P2/P3 binaries."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
assert Path('/.dockerenv').exists(), 'Docker-only'
root = Path(__file__).resolve().parents[2]
subprocess.run(['python3', str(root / 'apps/mysql_dsm/prepare_loader_build.py')], check=True)
source = root / 'apps/phase3/transparent/work/gem5'
clone = root / 'build/mysql_dsm/se-work/gem5'
for name in ('process.cc', 'faults.cc', 'mem_state.cc', 'syscall_emul.hh', 'syscall_desc.cc'):
    shutil.copy2(source / 'src/sim' / name, clone / 'src/sim' / name)
patch = root / 'apps/mysql_dsm/se-page-owner.patch'
subprocess.run(['patch', '-p1', '--forward', '-i', str(patch)], cwd=clone, check=True)
cmd = ['scons', 'build/ARM/gem5.fast', '--ignore-style', '-j8']
with (root / 'build/mysql_dsm/se-fixed-build.log').open('w') as log:
    subprocess.run(cmd, cwd=clone, stdout=log, stderr=subprocess.STDOUT, check=True)
binary = root / 'build/mysql_dsm/gem5-se-fixed.fast'
shutil.copy2(clone / 'build/ARM/gem5.fast', binary)
sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
manifest = dict(command=cmd, source=str(source), isolated=str(clone),
                binary=str(binary), sha256=sha(binary), patch_sha256=sha(patch),
                process_before_sha256=sha(source / 'src/sim/process.cc'),
                process_after_sha256=sha(clone / 'src/sim/process.cc'))
(root / 'build/mysql_dsm/se-fixed-build.json').write_text(json.dumps(manifest, indent=2)+'\n')
print(json.dumps(manifest, indent=2))
