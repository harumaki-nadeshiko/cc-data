#!/usr/bin/env python3
"""Reuse the pinned ARM connector; build distinct P5 CHI workload and tiny probe."""
import hashlib
import json
from pathlib import Path
import subprocess
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2];out=root/'build/mysql_dsm'
commands=[]
common=['aarch64-linux-gnu-g++','-O2','-g','-std=c++17','-Wall','-Wextra','-Werror',
        '-pthread','-march=armv8-a','-mno-outline-atomics','-DP5_SE','-DP5_CHI']
commands.append(common+['-static','apps/mysql_dsm/chi_probe.cc','-o',str(out/'chi_probe.arm')])
commands.append(common+['-I'+str(out/'connector-src/include'),'-I'+str(out/'connector-arm/include'),
    'apps/mysql_dsm/main.cc',str(out/'connector-arm/libmariadb/libmariadbclient.a'),'-ldl','-o',str(out/'mysql_dsm.chi.arm')])
with (out/'chi-build.log').open('w') as log:
    for cmd in commands: subprocess.run(cmd,cwd=root,stdout=log,stderr=subprocess.STDOUT,check=True)
result=dict(commands=commands,binaries={name:hashlib.sha256((out/name).read_bytes()).hexdigest()
    for name in ('chi_probe.arm','mysql_dsm.chi.arm')})
(out/'chi-build.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))
