#!/usr/bin/env python3
"""Isolate P3 gem5 source/build before applying P5 SE diagnostics or fixes."""
from pathlib import Path
import shutil
import subprocess
assert Path('/.dockerenv').exists(), 'Docker-only'
root = Path(__file__).resolve().parents[2]
work = root / 'build/mysql_dsm/se-work'
work.mkdir(exist_ok=True)
clone = work / 'gem5'
source = root / 'apps/phase3/transparent/work/gem5'
if not clone.exists():
    shutil.copytree(source, clone, symlinks=True,
                    ignore=shutil.ignore_patterns('build', '.git', '__pycache__', '.scons*'))
    (clone / 'build').mkdir()
    subprocess.run(['cp', '-a', '--reflink=auto', str(source / 'build/ARM'), str(clone / 'build/ARM')], check=True)
for name in ('apps', 'protocol', 'framework', 'modules', 'thirdparty', 'build', 'configs'):
    link = work / name
    if not link.exists():
        link.symlink_to(root / name, target_is_directory=True)
print(clone)
