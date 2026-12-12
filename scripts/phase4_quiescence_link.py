#!/usr/bin/env python3
"""Docker-only link/build in existing private P4 diagnostic tree."""
import hashlib
import json
from pathlib import Path
import subprocess

root=Path('/work')
tree=root/'build/tigon/isolated/gem5'
out=root/'quiescence-build'


def run(cmd,cwd,name):
    with (out/name).open('w') as f:
        r=subprocess.run(list(map(str,cmd)),cwd=cwd,stdout=f,stderr=subprocess.STDOUT)
    if r.returncode: raise SystemExit(r.returncode)


def main():
    assert Path('/.dockerenv').exists()
    link=json.loads((root/'node5-evidence/link-argv.json').read_text())
    link[link.index('-o')+1]=str(out/'gem5-quiescence.fast')
    run(link,tree/'build/ARM','link.log')
    ub=json.loads((root/'node5-evidence/final-build.json').read_text())['command']
    ub[ub.index('-o')+1]=str(out/'ubio-quiescence')
    run(ub,root,'ubio.log')
    net=['g++','-std=c++17','-O2','-Wall','-pthread','-I/work/build/framework/include','-I/work',
        '-I/work/thirdparty/zeromq/include',root/'modules/networksim/networksim_main.cc',
        root/'build/framework/lib/libframework_local.a','-L/work/thirdparty/zeromq/lib','-lzmq','-lpthread',
        '-o',out/'networksim-quiescence']
    run(net,root,'network.log')
    receipt=dict(commands=dict(gem5=link,ubio=ub,network=list(map(str,net))),
        sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in
            (out/'gem5-quiescence.fast',out/'ubio-quiescence',out/'networksim-quiescence')})
    (out/'binaries.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(json.dumps(receipt['sha256'],indent=2))


if __name__=='__main__': main()
