"""Read existing marker evidence; write a separate bounded diagnosis receipt."""
import collections
import hashlib
import itertools
import json
from pathlib import Path
import time

assert Path('/.dockerenv').exists(), 'Docker required'
base = Path('/evidence/jobs')
result = {'sample_epoch': time.time(), 'jobs': {}}
for label in ('2n1s-64tx', '2n1s-128tx'):
    job = base / label
    run = next((job / 'build/tigon').glob('sim-*'))
    receipt = run / 'result.json'
    row = {'run': str(run), 'receipt_present': receipt.exists(), 'nodes': {}}
    if receipt.exists():
        data = json.loads(receipt.read_text())
        row.update({k: data[k] for k in ('passed', 'elapsed_seconds', 'checks', 'exits_before_cleanup')})
    row['sha256'] = {p: hashlib.sha256((job/p).read_bytes()).hexdigest() for p in (
        'build/tigon/stability-study/gem5-validate.fast', 'build/tigon/bench_ycsb.elf',
        'build/bin/ubio', 'build/bin/networksim', 'apps/tigon/sim_config.py', 'apps/tigon/run_sim.py')}
    for node in range(2):
        samples = [json.loads(line) for line in (run/f'gem5-{node}-pc.jsonl').read_text().splitlines()]
        worker = [s for s in samples if s['cpu'] == '3']
        phases = [json.loads(line) for line in (run/f'node{node}/phase_stats.jsonl').read_text().splitlines()]
        txns = [p for p in phases if p['phase'] == 'txn']
        err = (run/f'node{node}/guest.err').read_text()
        row['nodes'][str(node)] = {
            'last_samples': samples[-6:],
            'last_marker': {k:v for k,v in phases[-1].items() if k != 'counters'},
            'boundary_markers': [{k:p[k] for k in ('commits','tick','wall_seconds')} for p in txns if p['commits'] in (42,43,48,49,64,65,128)],
            'max_identical_worker_samples': max((len(list(g)) for _,g in itertools.groupby((s['pc'],s['insts']) for s in worker)), default=0),
            'first_frozen_worker': next((s for s in worker if s['insts']=='31138038'), None),
            'guest_error_tail': err[-3000:],
            'last_persisted_order': [s for s in (run/f'gem5-{node}.log').read_text().splitlines() if '[ORDER-STATE]' in s][-1:],
            'last_persisted_ubcc': [s for s in (run/f'ubio-{node}.log').read_text().splitlines() if '[UBCC-STATE]' in s][-1:],
        }
    result['jobs'][label] = row
out = Path('/evidence/stall64-diagnosis-snapshot.json')
out.write_text(json.dumps(result, indent=2)+'\n')
print(out)
