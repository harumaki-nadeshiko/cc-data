#!/usr/bin/env python3
"""Read-only audit of an existing O3 campaign; never changes its verdict."""
import gzip
import json
import re
import sys
from collections import deque
from pathlib import Path

assert Path('/.dockerenv').exists(), 'Docker-only execution'
out = Path(sys.argv[1])
report = {'result': json.loads((out / 'result.json').read_text()), 'nodes': {}}
for node in range(2):
    record = {'device': 0, 'fsync': 0, 'panic': [], 'terminals': []}
    recent = deque(maxlen=18)
    try:
        with gzip.open(out / f'gem5{node}.log.gz', 'rt', errors='replace') as stream:
            for number, line in enumerate(stream, 1):
                recent.append(line.rstrip())
                if '[P3-DEVICE]' in line:
                    record['device'] += 1
                    record['fsync'] += ' op=fsync ' in line
                    record['last_device'] = line.rstrip()
                if 'panic:' in line or 'fatal:' in line or 'Traceback' in line:
                    record['panic'].append({'line': number, 'text': line.rstrip()})
                if any(tag in line for tag in ('P5-CHI EXIT', 'P5-CHI DRAIN',
                           'P5-CHI OBSERVATION', '[NODE-STATE]', 'doExitCleanup')):
                    record['terminals'].append({'line': number, 'text': line.rstrip()})
        record['gzip_complete'] = True
    except EOFError:
        record['gzip_complete'] = False
    record['log_tail'] = list(recent)
    for role in ('gem5', 'ubio'):
        states = {}
        with (out / f'{role}{node}.summary.log').open() as stream:
            for line in stream:
                for tag in ('ORDER-STATE', 'NODE-STATE', 'UBCC-STATE', 'HOME-ORDER-STATE'):
                    if f'[{tag}]' in line:
                        states[tag] = line.rstrip()
        record[role + '_states'] = states
    stats = out / f'node{node}/stats.txt'
    if stats.exists():
        with stats.open('rb') as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - (64 << 20)))
            text = stream.read().decode(errors='replace')
        for name, pattern in (
            ('sim_tick', r'^simTicks\s+(\d+)'),
            ('cpu1_insts', r'^system\.cpu1\.commitStats0\.numInsts\s+(\d+)')):
            matches = re.findall(pattern, text, re.M)
            record[name] = int(matches[-1]) if matches else None
    else:
        final = json.loads((out / 'final-stats-summary.json').read_text())[str(node)]
        record.update(sim_tick=final['tick'], cpu1_insts=final['cpu1'])
    error = (out / f'run{node}/n{node}/server-{report["result"]["mode"]}.err').read_text()
    record['server_ready'] = 'ready for connections' in error
    record['server_shutdown'] = 'Shutdown complete' in error
    record['p5'] = (out / f'node{node}/p5.log').read_text()
    report['nodes'][str(node)] = record
(out / 'terminal-audit.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report, indent=2))
