"""Copy observation header and produce reversible diagnostic-only patch."""
import argparse
from pathlib import Path
import subprocess
assert Path('/.dockerenv').exists()
p=argparse.ArgumentParser();p.add_argument('output',type=Path);a=p.parse_args()
a.output.mkdir(exist_ok=False)
src=Path('/work/apps/phase3/Observe.hh');s=src.read_text()
before=a.output/'Observe.hh.before';before.write_text(s)
s=s.replace('namespace gem5::phase3 {','#include "/work/apps/tigon/ru_capture_observer.hh"\nnamespace gem5::phase3 {',1)
s=s.replace('inline void observeThreads(System *system) {','inline void observeThreads(System *system) {\n    ruCapture(system);',1)
after=a.output/'Observe.hh';after.write_text(s)
d=subprocess.run(['diff','-u','--label','a/apps/phase3/Observe.hh','--label','b/apps/phase3/Observe.hh',str(before),str(after)],capture_output=True,text=True)
(a.output/'diagnostic-observe.patch').write_text(d.stdout)
