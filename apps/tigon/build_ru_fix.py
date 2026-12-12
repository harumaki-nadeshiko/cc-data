"""Build task-private UBIO plus ABI/unit checks in Docker; freeze inputs."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

assert Path('/.dockerenv').exists(), 'Docker required'
root=Path(__file__).resolve().parents[2]
out=root/'build/tigon/existing-sharer-ru-20261113/artifacts-stage1'
out.mkdir(parents=True,exist_ok=True)
mod=root/'modules/ubiomodule'
names=['ubio_main','UBCCController','ResidentDir','BackstoreSchemaA','BackstoreSchemaC',
       'BackstoreSchemaH64','BackstoreHostH64','NodeAddressMap','PeerExitCoordinator']
cmd=['g++','-std=c++17','-O2','-g','-Wall','-pthread','-I'+str(mod),
     '-I'+str(root/'build/framework/include'),'-I'+str(root),'-I'+str(root/'thirdparty/zeromq/include')]
cmd += [str(mod/(n+'.cc')) for n in names]
cmd += [str(root/'modules/hamodule/FlatBitmapDirectory.cc'),str(root/'modules/hamodule/HAController.cc'),
        str(root/'build/framework/lib/libframework_local.a'),'-L'+str(root/'thirdparty/zeromq/lib'),
        '-lzmq','-lpthread','-o',str(out/'ubio')]
with (out/'build.log').open('w') as log: subprocess.run(cmd,cwd=root,stdout=log,stderr=subprocess.STDOUT,check=True)
subprocess.run(['g++','-std=c++17','-I'+str(root),str(root/'tools/coherence_message_abi_test.cc'),
                '-o',str(out/'abi-test')],check=True)
subprocess.run([str(out/'abi-test')],check=True)
shutil.copy2(root/'build/tigon/isolated/gem5/build/ARM/gem5.fast',out/'gem5.fast')
manifest={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (out/'ubio',out/'gem5.fast',out/'abi-test')}
(out/'manifest.json').write_text(json.dumps(dict(command=cmd,binaries=manifest),indent=2)+'\n')
print(manifest)
