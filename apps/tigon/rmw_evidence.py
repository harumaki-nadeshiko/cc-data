"""RMW task receipt extraction. No simulation and no relabelling old failures."""
import hashlib
import json
import re
from pathlib import Path

assert Path('/.dockerenv').exists(), 'Docker required'
root=Path(__file__).resolve().parents[2]
out=root/'build/tigon/rmw-validation'
names=['sim-2n-1794225091435233378','sim-2n-1794225190153798490',
       'sim-2n-1794225952472483143','sim-1n-1794226379843084257',
       'sim-2n-1794228644560966304','sim-2n-1794229552657543811',
       'sim-2n-1794229697626078603','sim-2n-1794230707218847149',
       'sim-2n-1794231847466499876']
runs={}
for name in names:
    folder=root/'build/tigon'/name
    receipt=json.loads((folder/'result.json').read_text())
    nodes={}
    for n in range(receipt['nodes']):
        log=(folder/f'gem5-{n}.log').read_text(errors='replace')
        guest=(folder/f'node{n}/guest.log').read_text(errors='replace')
        err=(folder/f'node{n}/guest.err').read_text(errors='replace')
        ubio=(folder/f'ubio-{n}.log').read_text(errors='replace')
        states=re.findall(r'\[UBCC-STATE\].*',ubio)
        last=states[-1] if states else ''
        counters={k:int(v) for k,v in re.findall(r'(ll_commits|sc_attempts|sc_success|sc_fail_invalid|sc_fail_expired|write_commits|atomic_replays|turn_grants|turn_releases)=(\d+)',last)}
        ticks=re.findall(r'DSM SIM EXIT .*tick (\d+)',log)
        orders=re.findall(r'\[ORDER-STATE\].*',log)
        wal=folder/f'wal{n}_group_commit.txt'
        nodes[n]=dict(sim_ticks=ticks,sim_seconds=[int(t)/1e12 for t in ticks],
            metadata=[s for s in guest.splitlines() if s.startswith('P6 METADATA')],
            queue=[s for s in guest.splitlines() if s.startswith('P6 QUEUE')],
            latch=[s for s in guest.splitlines() if s.startswith('P6 LATCH')],
            final_order=orders[-1] if orders else '',
            ubcc_last_sample=last,ubcc_atomic_sample=counters,
            wal_bytes=wal.stat().st_size if wal.exists() else 0,
            consistency_count=err.count('TPC-C consistency check passed!'),
            failures=[s for s in log.splitlines() if any(k in s for k in ('panic:','event: SnpResp_I','Program aborted'))])
    runs[name]=dict(passed=receipt['passed'],wall_seconds=receipt['elapsed_seconds'],
        nodes=nodes,checks=receipt['checks'],drain=receipt.get('drain_metrics',{}),
        exits_before_cleanup=receipt['exits_before_cleanup'],commands=receipt['commands'],sha256=receipt['sha256'])
paths=['apps/tigon/platform.h','apps/tigon/prepare.py','apps/tigon/run_sim.py',
       'build/tigon/bench_ycsb.elf','build/tigon/bench_tpcc.elf',
       'build/tigon/latch_probe.elf','build/tigon/rmw-validation/gem5.opt']
identity={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in paths}
summary=dict(runs=runs,current_identity=identity,default_path='token-cas',
    remaining_failure='TPC-C 2n SnpResp_I/BUSY_INTR at PA 0x100100c0; forced-remote YCSB control-message cleanup timeout; successful samples do not erase failures',
    counters_scope='thread-local metadata API calls; hardware retries from periodic UBCC samples, not exact per-operation totals',
    native_test_log=str((out/'metadata-test-build.log').relative_to(root)))
(out/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
# Preserve a compact instruction-window extract identifying the surviving wait.
trace_root=root/'build/tigon/sim-2n-1794231847466499876'
for n in range(2):
    from collections import deque
    selected=deque(maxlen=160)
    for line in (trace_root/f'node{n}/trace.log').open():
        if any(key in line for key in ('wait4_stop','BufferedReader13fetch_message','0xffffe801011')):
            selected.append(line)
    (out/f'remote-cleanup-node{n}.trace').write_text(''.join(selected))
for name,r in runs.items():
    print(name, 'PASS' if r['passed'] else 'NONPASS',r['wall_seconds'])
    for n,d in r['nodes'].items():
        print(n,d['sim_seconds'],'WAL',d['wal_bytes'],d['metadata'],d['ubcc_atomic_sample'])
print('Evidence:',out/'summary.json')
