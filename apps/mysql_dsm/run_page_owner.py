#!/usr/bin/env python3
import json
from pathlib import Path
import subprocess
assert Path('/.dockerenv').exists()
root = Path(__file__).resolve().parents[2]
out = root / 'build/mysql_dsm/page-owner'
out.mkdir(exist_ok=False)
binary = out / 'probe.arm'
subprocess.run(['aarch64-linux-gnu-gcc','-O2','-static','-march=armv8-a',
                'apps/mysql_dsm/page_owner_probe.c','-o',str(binary)], check=True)
results = []
for name, gem5 in [('original', root / 'apps/phase3/transparent/work/gem5/build/ARM/gem5.fast'),
                   ('fixed', root / 'build/mysql_dsm/gem5-se-fixed.fast')]:
    d = out / name; d.mkdir()
    cmd = [str(gem5), '-d', str(d), str(root / 'apps/mysql_dsm/loader_config.py'),
           '--binary',str(binary),'--rootfs',str(root / 'apps/phase3/transparent/mysql-rootfs'),
           '--processes','2','--page-owner-probe','--ticks','2000000000000']
    with (d / 'sim.log').open('w') as log:
        r = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=120)
    guests = [(d/f'guest{i}.log').read_text() for i in range(2)]
    results.append(dict(name=name,command=cmd,rc=r.returncode,guests=guests,
                        passed=r.returncode==0 and all('PAGE OWNER PASS' in s for s in guests)))
(out/'result.json').write_text(json.dumps(results,indent=2)+'\n')
assert not results[0]['passed'] and results[1]['passed'], results
print(json.dumps(results,indent=2))
