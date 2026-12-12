"""P4-only post-guest lifetime; shared files are control receipts, never app data.

All peers remain simulated and clock-connected until aligned sim-time cuts have
zero endpoint/Home/network responsibilities. No fixed wall sleep is a drain.
"""
import ctypes
import json
import os
from pathlib import Path
import time


def atomic(path, data):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(data, sort_keys=True) + '\n')
    tmp.replace(path)


def home_zero(d):
    if d.get('home_kind') == 1:
        # HA owns FlatBitmap state, not UBCC's ResidentDir/H64 structures.
        # Check its actual responsibility fields; never fabricate absent UBCC
        # counters as zero to make the gate pass.
        required = ('outstanding', 'pending_requesters', 'resident_waiters', 'tombstones',
            'install_pending', 'persistence_pending', 'atomic_active', 'atomic_waiters',
            'atomic_revokes_pending', 'atomic_replay_inflight', 'pending_install',
            'pending_publication', 'pending_fences', 'ordinary_pending', 'clear_pending',
            'permission_pending', 'publication_pending', 'atomic_result_ack_pending',
            'fence_pending', 'fence_response_pending', 'pending_responses', 'delayed_messages',
            'pending_data_requests', 'pending_ha_requests', 'pending_ha_outputs')
        return all(d.get(k) == 0 for k in required)
    required = ('outstanding', 'pending_requesters', 'resident_waiters', 'tombstones',
        'waiting_clear', 'waiting_upgrade', 'write_reservations', 'persistence_waiters',
        'atomic_active', 'atomic_waiters', 'atomic_revokes_pending', 'atomic_replay_inflight',
        'pending_publication', 'pending_fences', 'ordinary_pending', 'clear_pending',
        'permission_pending', 'publication_pending', 'atomic_result_ack_pending',
        'fence_pending', 'fence_response_pending', 'pending_responses', 'delayed_messages',
        'pending_data_requests', 'pending_fills', 'pending_backstore_acks', 'meta_pending',
        'meta_deferred')
    return all(d.get(k) == 0 for k in required)


def cut_zero(rows, homes, network, target, quantum):
    if not rows or any(r.get('target') != target or r.get('pending') != 0 or
                       r.get('guest_drained') is not True for r in rows):
        return False
    if len(homes) != len(rows) or any(not home_zero(h) or h.get('tick', -1) < target-quantum
                                     for h in homes):
        return False
    return (network.get('pending') == 0 and network.get('tick', -1) >= target-quantum)


def run(m5, system, node, nodes, event):
    if event.getCause() != 'exiting with last active thread context' or event.getCode():
        raise RuntimeError('P4 quiescence requires successful natural guest exit')
    shared = Path(os.environ['P4_QUIESCENCE_DIR'])
    out = Path(m5.options.outdir)
    lib = ctypes.CDLL(None)
    pending = lib.p4QuiescencePending
    pending.restype = ctypes.c_uint64
    pending.argtypes = []
    guest_tick = int(m5.curTick())
    began = time.monotonic()
    calls = 0
    def drain():
        nonlocal calls
        m5.drain()
        calls += 1
    drain()
    atomic(shared / ('guest-%d.json' % node), dict(node=node, guest_tick=guest_tick,
        drained_tick=int(m5.curTick()), code=event.getCode()))
    # The original clock pump plus these bounded simulate slices keep this
    # endpoint serving remote traffic after all local ThreadContexts exited.
    quantum = 5000000  # 5us; larger than baseline 410ns network + 68ns data path
    limit = guest_tick + 10000000000  # 10ms simulated post-guest safety bound
    while not all((shared / ('guest-%d.json' % n)).exists() for n in range(nodes)):
        if m5.curTick() >= limit:
            raise RuntimeError('P4 sim-time bound waiting for peer guest exits')
        e = m5.simulate(min(quantum, limit-int(m5.curTick())))
        if e.getCause() != 'simulate() limit reached':
            raise RuntimeError('unexpected P4 peer-wait event: ' + e.getCause())
    guests = [json.loads((shared / ('guest-%d.json' % n)).read_text()) for n in range(nodes)]
    target = ((max(g['drained_tick'] for g in guests)//quantum)+5)*quantum
    quiet = 0
    rounds = []
    while target <= limit:
        if m5.curTick() > target:
            raise RuntimeError('P4 aligned cut already passed')
        if m5.curTick() < target:
            e = m5.simulate(target-int(m5.curTick()))
            if e.getCause() != 'simulate() limit reached':
                raise RuntimeError('unexpected P4 cut event: ' + e.getCause())
        # Do not invoke a blocking local drain while peers are parked at a cut
        # with nonzero network debt. Keep advancing together until clean first.
        row = dict(node=node, target=target, pending=int(pending()), guest_drained=True)
        atomic(shared / ('cut-%d-%d.json' % (target, node)), row)
        wall_end = time.monotonic()+120
        paths = [shared / ('cut-%d-%d.json' % (target,n)) for n in range(nodes)]
        while not all(p.exists() for p in paths):
            if time.monotonic() >= wall_end:
                raise RuntimeError('P4 wall safety bound waiting for aligned peer receipts')
            time.sleep(.01)  # host coordination only; no simulated completion credit
        rows = [json.loads(p.read_text()) for p in paths]
        homes = [json.loads((shared/('home-%d.json'%n)).read_text())
                 if (shared/('home-%d.json'%n)).exists() else {} for n in range(nodes)]
        net = json.loads((shared/'network.json').read_text()) if (shared/'network.json').exists() else {}
        # Publish the exact observed Home/network receipts too, then make a
        # deterministic consensus decision from ALL observers (not racing file reads).
        atomic(shared/('observe-%d-%d.json'%(target,node)), dict(homes=homes, network=net))
        observed = [shared/('observe-%d-%d.json'%(target,n)) for n in range(nodes)]
        while not all(p.exists() for p in observed):
            if time.monotonic() >= wall_end:
                raise RuntimeError('P4 wall safety bound waiting for Home observation consensus')
            time.sleep(.01)
        all_obs = [json.loads(p.read_text()) for p in observed]
        clean = all(cut_zero(rows,o['homes'],o['network'],target,quantum) for o in all_obs)
        quiet = quiet+1 if clean else 0
        rounds.append(dict(target=target, local_pending=row['pending'], clean=clean,
                           consecutive_clean=quiet, homes=homes, network=net))
        print('[P4-QUIESCENCE] node=%d tick=%d pending=%d clean=%d consecutive=%d' %
              (node,target,row['pending'],clean,quiet), flush=True)
        if quiet == 2:
            drain()
            final_tick = int(m5.curTick())
            final_pending = int(pending())
            # m5.simulate resumes DrainManager, so the final real drain may
            # advance retired CPU lifecycle events even with no guest threads.
            # Validate its NEW responsibilities instead of demanding zero ticks.
            atomic(shared/('final-%d.json'%node),dict(node=node,tick=final_tick,pending=final_pending))
            finals=[shared/('final-%d.json'%n) for n in range(nodes)]
            while not all(p.exists() for p in finals):
                if time.monotonic() >= wall_end:
                    raise RuntimeError('P4 final drain peer receipt safety bound')
                time.sleep(.01)
            final_rows=[json.loads(p.read_text()) for p in finals]
            if any(r['pending'] != 0 or not target <= r['tick'] <= target+quantum for r in final_rows):
                raise RuntimeError('P4 final drain created debt or exceeded checked horizon')
            result = dict(passed=True, node=node, nodes=nodes, guest_tick=guest_tick,
                end_tick=final_tick, quiescence_ticks=final_tick-guest_tick, rounds=rounds, final_peers=final_rows,
                local_pending=0, all_peer_pending_zero=True, home_zero=True, network_zero=True,
                aligned_cuts=True, wall_seconds=time.monotonic()-began, drain_calls=calls,
                fixed_sleep_drain=False, method='all-peer aligned sim-time cuts + Home/transport receipts')
            atomic(out/'quiescence.json', result)
            atomic(out/'drain.json', dict(calls=calls, global_drained=True,
                exit_tick=guest_tick,end_tick=final_tick,drain_ticks=final_tick-guest_tick,
                wall_seconds=time.monotonic()-began,tick_frequency=10**12,
                p4_quiescence=True, fixed_sleep=False,guest_helpers=0,helper_events=0))
            return
        target += quantum
    atomic(out/'quiescence.json',dict(passed=False,node=node,guest_tick=guest_tick,
        end_tick=int(m5.curTick()),rounds=rounds,reason='sim-time quiescence bound'))
    raise RuntimeError('P4 sim-time quiescence bound with nonzero/missing evidence')
