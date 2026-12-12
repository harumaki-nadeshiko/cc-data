#!/usr/bin/env python3
"""Compact app/protocol evidence; never equate advancing time with progress."""
import json
from pathlib import Path
import sys
import time
assert Path('/.dockerenv').exists()
out=Path(sys.argv[1]);wait=int(sys.argv[2]) if len(sys.argv)>2 else 0
end=time.monotonic()+wait
while wait and not (out/'result.json').exists() and time.monotonic()<end:time.sleep(2)
if (out/'result.json').exists():print((out/'result.json').read_text())
else:
    for d in sorted(out.glob('node[0-9]*')):
        n=d.name[4:];item=dict(node=n)
        for name in ('p5.log','p5.err','mysqld.err'):
            f=d/name;item[name]=f.read_text(errors='replace')[-3000:] if f.exists() else None
        run=out/('run'+n)/('n'+n)
        item['server']={f.name:f.read_text(errors='replace')[-2000:] for f in run.glob('server*.err')}
        for name in ('gem5','ubio'):
            f=out/(name+n+'.summary.log')
            item[name]=f.read_text(errors='replace').splitlines()[-3:] if f.exists() else []
        print(json.dumps(item,indent=2))
