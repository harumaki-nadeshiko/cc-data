"""Build private RU experiment artifacts inside Docker; never replace build/bin."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

assert Path('/.dockerenv').exists(), 'Docker required'
ROOT=Path(__file__).resolve().parents[2]
p=argparse.ArgumentParser();p.add_argument('--name',required=True);p.add_argument('--jobs',type=int,default=4)
a=p.parse_args()
out=ROOT/'build/tigon/existing-sharer-ru-20261113'/a.name
out.mkdir(parents=True,exist_ok=False)
tree=ROOT/'build/tigon/isolated/gem5'
wire=ROOT/'protocol/CoherenceMessage.hh'
shutil.copy2(wire,tree/'src/mem/ruby/protocol/chi/ep/CoherenceMessage.hh')
shutil.copy2(wire,ROOT/'gem5/src/mem/ruby/protocol/chi/ep/CoherenceMessage.hh')
mod=ROOT/'modules/ubiomodule'
sources=[mod/(n+'.cc') for n in ('ubio_main','UBCCController','ResidentDir','BackstoreSchemaA',
    'BackstoreSchemaC','BackstoreSchemaH64','BackstoreHostH64','NodeAddressMap','PeerExitCoordinator')]
sources += [ROOT/'modules/hamodule'/n for n in ('FlatBitmapDirectory.cc','HAController.cc')]
cmd=['g++','-std=c++17','-O2','-Wall','-pthread','-I'+str(mod),'-I'+str(mod/'mem/ruby'),
     '-I'+str(ROOT/'build/framework/include'),'-I'+str(ROOT),'-I'+str(ROOT/'thirdparty/zeromq/include')]
cmd += list(map(str,sources))+[str(ROOT/'build/framework/lib/libframework_local.a'),
    '-L'+str(ROOT/'thirdparty/zeromq/lib'),'-lzmq','-lpthread','-o',str(out/'ubio')]
with (out/'ubio-build.log').open('w') as log:
    subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,check=True)
env=dict(os.environ,FRAMEWORK_BACKEND_LIB=str(ROOT/'build/framework/lib/libframework_local.a'))
with (out/'gem5-build.log').open('w') as log:
    subprocess.run(['scons','build/ARM/gem5.fast','--ignore-style','-j'+str(a.jobs)],cwd=tree,
                   env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
shutil.copy2(tree/'build/ARM/gem5.fast',out/'gem5.fast')
inputs=sources+[wire,ROOT/'protocol/RURecovery.hh',ROOT/'modules/ubiomodule/ubio_types.hh',
                ROOT/'modules/ubiomodule/UpgradeWire.hh']
inputs += [ROOT/n for n in ('protocol/AtomicLiveness.hh','protocol/AtomicReplay.hh',
    'protocol/AtomicReservation.hh','protocol/OuterOrder.hh','modules/ubiomodule/UBCCController.hh',
    'framework/Port.cc','build/framework/lib/libframework_local.a')]
inputs += list((tree/'src/mem/ruby/protocol/chi/ep').glob('*.cc'))
inputs += list((tree/'src/mem/ruby/protocol/chi/ep').glob('*.hh'))
inputs += [tree/'src/mem/ruby/system/Sequencer.cc',out/'ubio',out/'gem5.fast']
inputs += [tree/'src/mem/ruby/protocol/chi'/n for n in ('CHI-cache.sm','CHI-cache-actions.sm',
    'CHI-cache-ports.sm','CHI-cache-transitions.sm')]
manifest={str(f.relative_to(ROOT)):hashlib.sha256(f.read_bytes()).hexdigest() for f in inputs}
(out/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(json.dumps({k:v for k,v in manifest.items() if k.endswith(('ubio','gem5.fast'))},indent=2))
