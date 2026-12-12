#!/usr/bin/env python3
"""P5-only Ruby capacity build on top of the isolated SE owner fix."""
import json
from pathlib import Path
import subprocess
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
manifest=root/'build/mysql_dsm/se-fixed-build.json'
if not manifest.exists():
    subprocess.run(['python3','apps/mysql_dsm/build_se_fixed.py'],cwd=root,check=True)
clone=root/'build/mysql_dsm/se-work/gem5'
subprocess.run(['python3','apps/mysql_dsm/apply_evidence.py'],cwd=root,check=True)
commands=[['scons','setconfig','build/ARM','NUMBER_BITS_PER_SET=256'],
          ['scons','build/ARM/gem5.fast','--ignore-style','-j8']]
with (root/'build/mysql_dsm/chi-gem5-build.log').open('w') as log:
    for cmd in commands:subprocess.run(cmd,cwd=clone,stdout=log,stderr=subprocess.STDOUT,check=True)
subprocess.run(['python3','apps/mysql_dsm/freeze_chi.py'],cwd=root,check=True)
