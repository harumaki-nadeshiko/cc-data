#!/usr/bin/env python3
"""Read bounded progress evidence; advancing ticks alone are never a PASS."""
import json
from pathlib import Path
import sys
import time

assert Path('/.dockerenv').exists(), 'Docker-only'
out = Path(sys.argv[1])
if len(sys.argv) > 2:
    until = time.monotonic() + int(sys.argv[2])
    while not (out / 'result.json').exists() and time.monotonic() < until:
        time.sleep(2)
if (out / 'result.json').exists():
    result = json.loads((out / 'result.json').read_text())
    for stage in result.get('stages', []):
        stage['denial_count'] = len(stage.get('denials', []))
        stage['denials'] = sorted(set(stage.get('denials', [])))
    print(json.dumps({k: v for k, v in result.items() if not k.startswith('cleanup_ps')}, indent=2))
else:
    for stage in ('prepare', 'recover'):
        sim = out / stage
        if not sim.exists():
            continue
        summary = dict(stage=stage)
        for name in ('p5.log', 'p5.err', 'mysqld.err'):
            path = sim / name
            summary[name] = path.read_text(errors='replace')[-6000:] if path.exists() else None
        path = out / 'n0' / ('server-' + stage + '.err')
        summary['server_error'] = path.read_text(errors='replace')[-4000:] if path.exists() else None
        calls, thread_lines, devices, errors = {}, [], [], []
        for line in (sim / 'sim.log').open(errors='replace'):
            if '[P3-THREAD-SAMPLE]' in line:
                summary['sample'] = line.strip(); thread_lines = []
            if '[P3-THREAD]' in line:
                thread_lines.append(line.strip())
            if '[P3-DEVICE] ' in line:
                devices.append(line.strip())
            if any(x in line for x in ('fatal:', 'panic:', 'P3-MANIFEST-DENY', 'P3-ENOSYS', 'P5-SE-EXIT')):
                errors.append(line.strip())
        summary['device_count'] = len(devices)
        summary['last_devices'] = devices[-4:]
        summary['threads'] = [s for s in thread_lines if ' status=0 ' in s]
        summary['sample_contexts'] = len(thread_lines)
        summary['errors'] = errors[-20:]
        print(json.dumps(summary, indent=2))
