"""Private guest build; do not overwrite the frozen marker ELF or source tree."""
import argparse
from pathlib import Path
import subprocess
import shutil
import json
import hashlib
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
ap=argparse.ArgumentParser()
ap.add_argument('--workload',choices=('ycsb','tpcc'),default='ycsb')
ap.add_argument('--name',default='retry-guest-a06')
ap.add_argument('--business-barrier',action='store_true')
a=ap.parse_args()
out=root/'build/tigon'/a.name
out.mkdir(exist_ok=False)
source=out/'source';shutil.copytree(root/'build/tigon/source',source)
p=source/'core/Executor.h';text=p.read_text()
assert text.count('random.uniform_dist(0, context.sleep_time)')==2
text='#include "apps/tigon/RetryBackoff.hh"\n'+text
text=text.replace('uint64_t last_seed = 0;',
    'uint64_t last_seed = 0;\n        tigon_dsm::RetryBackoff retry_backoff(coordinator_id, id);')
text=text.replace('random.uniform_dist(0, context.sleep_time)','retry_backoff.delay(context.sleep_time)')
p.write_text(text)
if a.business_barrier:
    main=source/('bench_'+a.workload+'.cpp');t=main.read_text()
    assert t.count('c.start();')==1 and 'business_end_barrier' not in t
    anchor='        db.check_consistency(context);' if a.workload=='tpcc' else 'c.start();'
    at=t.rfind(anchor);assert at>=0
    t=t[:at]+t[at:].replace(anchor,anchor+'\n    tigon_dsm::business_end_barrier(FLAGS_id, context.coordinator_num);',1)
    main.write_text('#include "apps/tigon/business_barrier.h"\n'+t)
misc=[]
for directory in ('common','protocol/Pasha','protocol/TwoPLPasha','protocol/SundialPasha','core'):
    misc+=sorted((source/directory).rglob('*.cpp'))
cmd=['aarch64-linux-gnu-g++','-std=c++17','-O1','-g','-pthread',
     '-I'+str(root),'-I'+str(source),'-I'+str(root/'apps/tigon/upstream/dependencies/cxlalloc'),
     '-include','unistd.h','-include','array','-include','algorithm','-include','gflags/gflags.h',
     '-march=armv8-a','-mno-outline-atomics','-static',str(source/('bench_'+a.workload+'.cpp'))]
cmd+=list(map(str,misc))+[str(root/'apps/tigon/platform.cc'),
    '-L'+str(root/'build/tigon/deps-arm/lib'),'-I'+str(root/'build/tigon/deps-arm/include'),
    '-lglog','-lgflags','-Wl,--whole-archive','-lpthread','-Wl,--no-whole-archive','-o',str(out/('bench_'+a.workload+'.elf'))]
(out/'command.json').write_text(json.dumps(cmd,indent=2))
with (out/'build.log').open('w') as log: subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,check=True)
files=[p,root/'apps/tigon/RetryBackoff.hh',out/('bench_'+a.workload+'.elf')]
if a.business_barrier: files += [main,root/'apps/tigon/business_barrier.h']
(out/'manifest.json').write_text(json.dumps({str(f.relative_to(root)):hashlib.sha256(f.read_bytes()).hexdigest() for f in files},indent=2))
