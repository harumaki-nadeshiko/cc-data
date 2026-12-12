"""Reuse the Phase-2 topology unchanged, with an explicit guest environment.

glog's static initialization otherwise calls NSS/getpwuid_r and opens a socket
before main(). No syscall replacement is needed for a logging user name.
"""
from pathlib import Path
import json
import os
import re
import m5
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
config = Path(__file__).resolve().parents[2] / 'configs/dsm_smoke.py'
source = config.read_text()
manifest_code = '''
import json
import re
p6_hnfs = [obj for obj in system.descendants()
           if hasattr(obj, 'is_HN') and bool(obj.is_HN)]
p6_profile = os.environ.get('EP_HA_PROFILE', 'ubcc')
p6_requested = os.environ.get('UBCC_RU_COMBINE', '0')
p6_effective = p6_profile != 'ha-vi' and p6_requested == '1'
if 'TIGON_RU_HNF_COMBINE' in os.environ:
    p6_effective = os.environ['TIGON_RU_HNF_COMBINE'] == '1'
    for obj in p6_hnfs: obj.ubcc_ru_combine = p6_effective
p6_rows = [dict(path=obj.path(), ru_combine=bool(obj.ubcc_ru_combine)) for obj in p6_hnfs]
for obj in p6_hnfs:
    if 'ubcc_ru_recovery_observer' in obj._params:
        obj.ubcc_ru_recovery_observer = p6_profile == 'ubcc'
        match = re.search(r'hnf_node[0-9]+_s([0-9]+)', obj.path())
        obj.ha_home_socket = int(match.group(1)) if match else 0
        obj.ha_node_backend = next(x for x in system.descendants() if x.__class__.__name__ == 'EPBackend')
    if 'ubcc_ru_legacy_split' in obj._params:
        obj.ubcc_ru_legacy_split = p6_profile == 'ubcc' and os.environ.get('P6_RU_PEER_VERSION','1') == '0'
assert p6_rows and all(row['ru_combine'] == p6_effective for row in p6_rows)
p6_manifest = dict(profile=p6_profile, requested_rucomb=p6_requested,
                   hnf_policy_override=os.environ.get('TIGON_RU_HNF_COMBINE'),
                   effective_rucomb=p6_effective, hnf=p6_rows,
                   ha_native_combined=p6_profile == 'ha-vi',
                   recovery_version=1,active_retry_budget=8,recovery_query_ticks=1000000000,
                   peer_version=int(os.environ.get('P6_RU_PEER_VERSION','1')),
                   recovery_observer_supported=all('ubcc_ru_recovery_observer' in x._params for x in p6_hnfs))
(Path(m5.options.outdir)/'ru-config.json').write_text(json.dumps(p6_manifest, indent=2)+'\\n')
print('P6 RU CONFIG', json.dumps(p6_manifest, sort_keys=True), flush=True)
'''
source = source.replace('m5.instantiate()', manifest_code+'\nm5.instantiate()')
anchor = 'p.executable = args.binary'
assert source.count(anchor) == 1
sockets = int(os.environ.get('TIGON_DSM_SOCKETS', '1'))
socket_env = ', "TIGON_DSM_SOCKETS=%d"' % sockets if sockets > 1 else ''
source = source.replace(anchor, anchor +
    '\n    p.env = ["USER=tigon", "TIGON_DSM_SIM=1"' + socket_env + ']')
source = source.replace('pa = (args.node << 40) + 0x100000',
                        'pa = (args.node << 40) + 0x1000000')
if os.environ.get('TIGON_BENCH_ARGS'):
    # Five simultaneous pthreads: main, input, logger, worker, manager.
    # Reserve six SE contexts in three local two-core CHI clusters.
    assert 'count = DEFAULT_L * DEFAULT_D' in source
    source = source.replace('count = DEFAULT_L * DEFAULT_D',
        'import ruby.CHI_ubcc_framework as p6_chi\np6_chi.DEFAULT_D = 3\ncount = DEFAULT_L * 3')
    arguments = json.loads(os.environ['TIGON_BENCH_ARGS'])
    guest_env = '"TIGON_DSM_SIM=1"' + socket_env + ']'
    source = source.replace(guest_env,
        '"TIGON_DSM_SIM=1"' + socket_env + ', "TIGON_TXNS=%d"]'
        % int(os.environ.get('TIGON_TXNS', '2')))
    if os.environ.get('TIGON_PHASE_MARKERS') == '1':
        source = source.replace('p.env = ["USER=tigon",',
                                'p.env = ["TIGON_PHASE_MARKERS=1", "USER=tigon",')
        source = source.replace('system.mmap_using_noreserve = True',
            'system.mmap_using_noreserve = True\nsystem.exit_on_work_items = True')
        source = source.replace('event = m5.simulate(100000000000)',
            'from phase_observer import PhaseObserver\n'
            'p6_observer = PhaseObserver(system, args.node)\n'
            'event = p6_observer.simulate()')
    source = re.sub(r'p.cmd = \[args.binary, str\(args.node\).*?str\(args.rounds\)\]',
                    'p.cmd = [args.binary] + ' + repr(arguments), source, flags=re.S)
    source = source.replace('cpu.workload = [p]',
                            'cpu.workload = [p] if i == 0 else system.cpu[0].workload')
    # Let Process::initState allocate ELF pages from the SAME MemPool used for
    # stacks/heap. defer_map maps PAs but does not reserve them in that pool;
    # the old fixed 1MiB placement aliases a growing stack with .text.
    begin = source.index('# Each SE process gets private executable pages')
    end = source.index('system.memories =', begin)
    source = source[:begin] + source[end:]
    source = source.replace('"tick", m5.curTick()', '"code", event.getCode(), "tick", m5.curTick()')
    if os.environ.get('TIGON_DRAIN') == '1':
        # Measure the real global DrainManager operation, not an elapsed-time
        # surrogate. This adds no simulated event or guest instruction.
        drain_code = '''
import json
import time
from _m5 import drain as p6_drain
p6_exit_tick = m5.curTick()
p6_manager = p6_drain.DrainManager.instance()
p6_started = time.monotonic()
print("P6 DRAIN BEGIN", p6_exit_tick, flush=True)
m5.drain()
p6_drain_result = dict(calls=1, global_drained=p6_manager.isDrained(),
    exit_tick=p6_exit_tick, end_tick=m5.curTick(),
    drain_ticks=m5.curTick()-p6_exit_tick,
    wall_seconds=time.monotonic()-p6_started,
    tick_frequency=int(m5.ticks.fromSeconds(1.0)),
    guest_helpers=0, helper_events=0, fixed_sleep=False)
assert p6_drain_result['global_drained']
(Path(m5.options.outdir)/'drain.json').write_text(json.dumps(p6_drain_result, indent=2)+'\\n')
print("P6 DRAIN END", json.dumps(p6_drain_result, sort_keys=True), flush=True)
'''
        source = source.replace('print("DSM SIM EXIT",',
            drain_code + '\nprint("DSM SIM EXIT",')
        if os.environ.get('TIGON_PHASE_MARKERS') == '1':
            source = source.replace('m5.drain()\np6_drain_result',
                'p6_observer.snapshot("drain_begin")\nm5.drain()\n'
                'p6_observer.snapshot("drain_end")\np6_drain_result')
    source = source.replace('if event.getCause() != "exiting with last active thread context":',
                            'if event.getCause() != "exiting with last active thread context" or event.getCode():')
    manifest = json.loads((config.parent/'phase3/syscall_manifest.json').read_text())
    allow = Path(m5.options.outdir)/'syscalls.allow'
    allow.parent.mkdir(parents=True, exist_ok=True)
    allow.write_text('\n'.join(sorted({n for group in ('allow','passthrough','implement') for n in manifest[group]})))
    os.environ['P3_PERSISTENT_DEVICE'] = '1'
    os.environ['P3_SYSCALL_ALLOW'] = str(allow)
if os.environ.get('P6_TEST_POST_BARRIER_READ'):
    source=source.replace('p.env = [','p.env = ['+repr('P6_TEST_POST_BARRIER_READ='+os.environ['P6_TEST_POST_BARRIER_READ'])+', ')
exec(compile(source, str(config), 'exec'), dict(__file__=str(config), __name__='__m5_main__'))
