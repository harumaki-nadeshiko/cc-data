#!/usr/bin/env python3
"""Docker-only minimal loader matrix. Failures are expected evidence, never ignored."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
assert Path('/.dockerenv').exists(), 'Docker-only'
root = Path(__file__).resolve().parents[2]
p = argparse.ArgumentParser()
p.add_argument('--out', type=Path, required=True)
p.add_argument('--gem5', type=Path, default=root / 'apps/phase3/transparent/work/gem5/build/ARM/gem5.fast')
p.add_argument('--diagnostic', action='store_true')
a = p.parse_args()
out = a.out.resolve(); out.mkdir(parents=True, exist_ok=False)
rootfs = root / 'apps/phase3/transparent/mysql-rootfs'
probe = root / 'build/mysql_dsm/thread_probe.dynamic.arm'
results = []
for kind, binary, extra, marker in (
    ('threads', probe, [], 'THREAD PROBE PASS'),
    ('mysql-version', rootfs / 'usr/sbin/mysqld', ['--arg=--no-defaults', '--arg=--version'], '8.0.46')):
    for count, zero in ((1, True), (2, True), (2, False)):
        name = f'{kind}-{count}p-zero{int(zero)}'
        d = out / name; d.mkdir()
        cmd = [str(a.gem5.resolve()), '-d', str(d), str(root / 'apps/mysql_dsm/loader_config.py'),
               '--binary', str(binary), '--rootfs', str(rootfs), '--processes', str(count)] + extra
        if not zero:
            cmd += ['--no-zero-pages']
        start = time.monotonic()
        env = dict(os.environ)
        if a.diagnostic:
            env['P5_SE_DIAG'] = '1'
        with (d / 'sim.log').open('w') as log:
            c = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, env=env, cwd=root, timeout=180)
        guests = [(d / f'guest{i}.log').read_text(errors='replace') if (d / f'guest{i}.log').exists() else '' for i in range(count)]
        item = dict(name=name, command=cmd, rc=c.returncode, wall=time.monotonic()-start, guests=guests,
                    passed=c.returncode == 0 and all(marker in s for s in guests),
                    gem5_sha256=hashlib.sha256(a.gem5.read_bytes()).hexdigest(),
                    binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest())
        results.append(item)
        (out / 'result.json').write_text(json.dumps(results, indent=2)+'\n')
        print(json.dumps(item), flush=True)
