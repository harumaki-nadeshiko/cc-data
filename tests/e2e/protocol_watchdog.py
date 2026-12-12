#!/usr/bin/env python3
"""Independent wall-clock watchdog. Ticks and protocol retries are not work.

Only completed guest logical operations/rounds reset the business clock. A
successful SC is useful for exclusive-only tests; LL and failed SC never are.
The runner owns termination; this process writes a durable failure/snapshot.
"""
import argparse
import collections
import json
import pathlib
import re
import time
import os
import types
import sys
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2] / 'scripts'))
from bounded_logs import Accumulator
from fence_evidence import Snapshots
from order_evidence import Decoder


# Only live obligations are zero-at-exit gauges. Directory occupancy and retired
# watermarks are intentionally absent. Result payload replay state is live work.
LIVE_COUNTERS = ('outstanding', 'pending_requesters', 'resident_waiters', 'tombstones',
    'atomic_active', 'atomic_waiters', 'atomic_replay_inflight', 'atomic_replay_done',
    'atomic_revokes_pending', 'atomic_tokens', 'atomic_turns', 'atomic_continuation_credits',
    'pending_release', 'cpu_pending_atomics', 'cpu_pending', 'cpu_pending_ordinary',
    'pending_grants', 'pending_clear', 'pending_publication', 'pending_fences',
    'pending_install', 'pending_invalidate', 'store_queue', 'result_ack_streams',
    'pending_requests', 'pending_children', 'pending_order', 'pending_cuts',
    'waiting_clear', 'waiting_upgrade', 'write_reservations', 'persistence_waiters',
    'install_pending', 'persistence_pending', 'pending_responses',
    'order_live', 'order_children', 'order_fences', 'order_payloads',
    'pending_order_ack', 'store_queue_depth', 'pending_outputs', 'pending_controls',
    'pending_ordinary', 'pending_ll')
HOME_NATIVE_LIVE = ('ordinary_pending', 'clear_pending', 'permission_pending',
                    'publication_pending', 'atomic_result_ack_pending',
                    'fence_pending', 'fence_terminal')
LIVE_COUNTERS += HOME_NATIVE_LIVE
REQUIRED_COUNTERS = {
    'home': ('outstanding', 'pending_requesters', 'resident_waiters', 'tombstones',
             'pending_clear', 'pending_publication', 'pending_fences', 'pending_install',
             'atomic_active', 'atomic_waiters', 'atomic_replay_inflight', 'atomic_replay_done',
             'atomic_revokes_pending', 'atomic_tokens', 'atomic_turns', 'atomic_continuation_credits'),
    'ep': ('pending_requests', 'pending_grants', 'pending_clear', 'pending_publication',
           'pending_fences', 'pending_children', 'pending_release', 'pending_order_ack', 'store_queue'),
    'cpu': ('cpu_pending', 'cpu_pending_atomics', 'pending_release', 'pending_fences'),
    'node': ('pending',),
}


def endpoints(expected):
    """Normalize an explicit topology; never derive a complete set from seen logs."""
    if not expected:
        return {}
    nodes = expected.get('nodes', [])
    if isinstance(nodes, str):
        nodes = int(nodes) if nodes.isdigit() else nodes.split(',')
    nodes = range(nodes) if isinstance(nodes, int) else nodes
    nodes = [str(n) for n in nodes]
    if not nodes:
        return {}
    sockets = int(expected.get('sockets', 1))
    cpus = int(expected.get('cpus_per_node', 4))
    pairs = {n + ':' + str(s) for n in nodes for s in range(sockets)}
    def configured(name, fallback):
        value = expected.get('expected_' + name, expected.get(name, fallback))
        return set(value.split(',')) if isinstance(value, str) else set(map(str, value))
    return dict(home=configured('homes', pairs),
                ep=set(map(str, expected.get('eps', pairs))),
                cpu=configured('cpus', {n + ':' + str(c) for n in nodes for c in range(cpus)}),
                node=set(nodes))


def fields(line):
    return dict(re.findall(r"([A-Za-z_][A-Za-z_0-9]*)=([^\s]+)", line))


class Progress:
    def __init__(self, now, stall=120, startup=120, stage_ticks=3000000000,
                 stage_seconds=120, expected=None):
        self.start = self.last = now
        self.stall, self.startup, self.stage_ticks = stall, startup, stage_ticks
        self.roi = False
        self.completed = set()
        self.pending = {}
        self.thread_pending = {}
        self.logical_terminal = set()
        self.primitive_terminal = set()
        self.cpu_contexts = {}
        self.tc254_b = {}
        self.oldest = {}
        self.snapshots = {}
        self.recent = collections.deque(maxlen=128)
        self.failure = None
        self.business = 0
        self.turns = {}
        self.queued = {}
        self.seen_home = set()
        self.seen_cpu = set()
        self.guest_threads = {}
        self.expected_config = expected or {}
        self.expected = endpoints(expected)
        self.strict = bool(self.expected_config.get('strict', False))
        if self.strict:
            canonical = endpoints(dict(nodes=self.expected_config.get('nodes', []),
                                       sockets=self.expected_config.get('sockets', 1), cpus_per_node=4))
            if not canonical or self.expected.get('cpu') != canonical['cpu']:
                self.failure = 'FAIL_OBSERVATION: manifest omits configured CPU endpoints'
            elif self.expected.get('home') not in (canonical['home'],
                    {str(n * int(self.expected_config.get('sockets', 1)) + s)
                     for n in range(len(canonical['node'])) for s in range(int(self.expected_config.get('sockets', 1)))}):
                self.failure = 'FAIL_OBSERVATION: manifest omits configured Home endpoints'
        self.endpoint_states = {}
        self.stage_seconds = stage_seconds
        self.transactions = {}
        self.transaction_stages = {}
        self.cuts = {}
        self.native_cuts = {}
        self.cut_descriptors = {}
        self.fence_snapshots = Snapshots()
        self.stream_ticks = {}
        self.terminal_ids = set()
        self.tc254_events = collections.defaultdict(list)
        self.tc254_guest = {}
        self.tc254_done = {}
        self.tc254_confirmed = set()
        self.tc254_rejections = {}
        self.phase = 'startup'
        self.phase_started = now
        self.phase_times = {}
        self.round_terminals = {}
        self.evidence_decoder = Decoder()

    def consume(self, source, line, now):
        if getattr(line, 'truncated', False):
            # A bounded diagnostic is not a malformed protocol event and cannot
            # establish business progress. Full bytes remain at the raw locator.
            self.recent.append((source, str(line)))
            return
        try:
            self._consume(source, line, now)
        except (KeyError, ValueError, TypeError) as error:
            self.failure = 'FAIL_OBSERVATION: malformed protocol evidence ' + str(error) + ' ' + line.rstrip()

    def _consume(self, source, line, now):
        self.recent.append((source, line.rstrip()))
        e = self.evidence_decoder.expand(line, fields(line))
        if '[ORDER-INJECT]' in line and e.get('phase') in ('REJECTED', 'EXPIRED'):
            # A completed round may legitimately expire an armed-but-never-
            # triggered entry. The strict fence checker still requires a real
            # target completion delay, so this is not a premature not-armed.
            completed_expiry = (e.get('phase') == 'EXPIRED' and
                e.get('afterReturn') == '1' and
                e.get('reason') == 'armed-not-triggered')
            if not completed_expiry:
                self.failure = 'FAIL_INJECTION_NOT_ARMED: perturbation not armed ' + str(e)
        self.consume_order(source, line, e, now)
        if '[LLSC-CONTEXT]' in line:
            # Sequencer version is not the guest thread index (data versions
            # are commonly 1/3/5/7). Bind the actual configured CPU object;
            # do not merge every thread on a node or infer from version alone.
            node = re.search(r'gem5_tc\d+_node(\d+)/', source)
            cpu = re.search(r'(?:^|\.)cpu(\d+)\.data_sequencer', e.get('seq',''))
            if node and cpu:
                self.guest_threads[(node[1],e['seq_cpu'])] = str(int(cpu[1]) % 4)
                self.cpu_contexts[(node[1], e['seq_cpu'])] = e
        if '[E2E_META]' in line and not self.roi:
            self.roi=True
            self.last=now
        if '[UBCC-STATE]' in line or '[CPU-STATE]' in line or '[ATOMIC-MONITOR]' in line:
            self.snapshots[(source, e.get('node', 'home'), e.get('cpu', 'home'),
                            e.get('context',''),e.get('generation',''))] = line.rstrip()
            if int(e.get('turn_expiries', '0')):
                self.failure = 'FAIL_PROTOCOL_STALL: normal protected turn expired'
            if '[UBCC-STATE]' in line:
                self.seen_home.add(source)
            if '[CPU-STATE]' in line:
                self.seen_cpu.add(source)
            if 'tick' in e:
                tick=int(e['tick'])
                for key,(start,state) in self.oldest.items():
                    if key[0]==source and tick-start>self.stage_ticks:
                        self.failure='FAIL_PROTOCOL_STALL: accepted K/child obligations exceeded fixed service bound '+str(state)
        if '[ATOMIC-REVOKE]' in line and e.get('phase')=='RESERVATION_REVOKE':
            linekey=(source,str(int(e['line'],0)))
            live=self.turns.get(linekey)
            if live and live.get('token')==e.get('token'):
                if e.get('reason')!='owner':
                    self.failure='FAIL_PROTOCOL_STALL: external revoke inside protected round '+str(e)
                self.turns.pop(linekey,None)
        if '[ATOMIC-CPU]' in line:
            context = self.cpu_contexts.get((e.get('node'), e.get('cpu')), {})
            k = tuple(str(e.get(n, context.get(n, self.expected_config.get(n, '0'))))
                      for n in ('session', 'node', 'socket', 'cpu', 'contextGeneration', 'invocation'))
            if e.get('phase') == 'INVOKE':
                self.roi = True
                if k not in self.primitive_terminal:
                    self.pending.setdefault(k, (now, e))
            elif e.get('phase') == 'RETURN':
                self.pending.pop(k, None)
                self.primitive_terminal.add(k)
                # A primitive LL or failed SC is NOT a logical loop return.
                if str(self.expected_config.get('tc', '')) != '254' and (e.get('op') in ('0', '1', '2') or (e.get('op') == '4' and e.get('success') == '1')):
                    self.advance(('cpu',) + k, now)
        # A primitive LL is not a business operation. Only an explicit logical
        # BEGIN owns a retry-loop deadline; terminal identities survive late logs.
        if '[LOGICAL-OP]' in line:
            k = tuple(str(e.get(n, self.expected_config.get(n, '0'))) for n in
                      ('session', 'node', 'socket', 'cpu', 'contextGeneration',
                       'tc', 'round', 'stage', 'role', 'operation'))
            if e.get('phase') == 'BEGIN' and k not in self.logical_terminal:
                self.thread_pending.setdefault(k, (now, e))
            elif e.get('phase') in ('RETURN', 'CANCEL'):
                self.logical_terminal.add(k)
                self.thread_pending.pop(k, None)
                self.advance(('logical',) + k, now)
        if '[M1-' in line and any(x in line for x in ('[M1-OP]', '[M1-RESET]', '[M1-RESULT]', '[M1-STATE]', '[M1-ABA]', '[M1-CAS]', '[M1-ADD]', '[M1-XCHG]')):
            self.roi = True
            self.advance((source, line.strip()), now)
            # cpu is a Sequencer version, not the guest thread index. Per-node
            # completion only clears matching evidence when it is unambiguous.
        if '[SE-ROUND]' in line or '[SE-RESULT]' in line:
            self.roi = True
            if e.get('errors') == '0':
                identity = ('se', str(self.expected_config.get('session', '0')),
                    str(self.expected_config.get('tc', '0')), e.get('node'),
                    e.get('socket', '0'), e.get('cpu', e.get('thread', '0')),
                    e.get('contextGeneration', 'guest'), e.get('round', e.get('rounds')),
                    e.get('stage', 'main'), e.get('role', 'coordinator'),
                    'result' if '[SE-RESULT]' in line else 'round')
                self.advance(identity, now)
                self.logical_terminal.add(identity)
        if '[ORDER-MONITOR-B]' in line:
            self.tc254_b[e['round']] = e
            self.confirm_monitor_rounds(now)
        if '[ATOMIC]' in line and e.get('phase') not in ('REPLAY', 'QUEUED'):
            k = (source, e.get('session'), e.get('node'), e.get('socket'), e.get('reqId'))
            if e.get('phase') == 'COMMIT':
                self.oldest.pop(k, None)
            elif e.get('phase') == 'ACCEPT':
                self.oldest.setdefault(k, (int(e['tick']), e))
            if 'tick' in e:
                tick = int(e['tick'])
                for key, (start, state) in self.oldest.items():
                    if key[0] == source and tick - start > self.stage_ticks:
                        self.failure = 'FAIL_PROTOCOL_STALL: accepted K exceeded fixed service bound ' + str(state)
        if '[ATOMIC]' in line and 'ticket' in e:
            identity=(source,e.get('session'),e.get('node'),e.get('socket'),e.get('reqId'))
            # Normalize HA decimal vs UBCC hex line spelling.
            linekey=(source,str(int(e['line'],0)))
            if e.get('phase')=='QUEUED':
                self.queued.setdefault(identity,(linekey,int(e['ticket']),int(e['tick'])))
            elif e.get('phase')=='ACCEPT':
                ticket=int(e['ticket'])
                if e.get('op')!='4' and any(l==linekey and t<ticket for k,(l,t,_) in self.queued.items() if k!=identity):
                    self.failure='FAIL_THREAD_STARVATION: younger admission ticket bypassed older parent '+str(e)
                self.queued.pop(identity,None)
            elif e.get('phase')=='COMMIT':
                if e.get('op')=='3' and e.get('token','0')!='0':
                    self.turns[linekey]=e
                elif e.get('op')=='4' and e.get('success') in ('1','true'):
                    self.turns.pop(linekey,None)

    def advance(self, k, now):
        if k not in self.completed:
            self.completed.add(k)
            self.business += 1
            self.last = now

    def stream(self, source, e):
        # Tick clocks from distinct simulator processes are never subtracted.
        # A split evidence file may be consumed ahead of diagnostics from the
        # same simulator. Never use that ingestion skew as simulated age.
        return (source,)

    def identity(self, e, names):
        values = tuple(e[n] for n in names)
        if any(v in ('', '-', 'unknown') for v in values):
            raise ValueError('incomplete stable identity')
        return values

    def state_endpoint(self, source, line, e):
        roles = [('home', ('[UBCC-STATE]', '[HOME-STATE]')), ('ep', ('[EP-STATE]',)),
                 ('cpu', ('[CPU-STATE]',)), ('node', ('[NODE-STATE]',))]
        for role, tags in roles:
            if not any(tag in line for tag in tags):
                continue
            node = e.get('node')
            socket = e.get('socket')
            # Legacy M1/M2 snapshots omit node/socket at Home. Bind the actual
            # process path, not a single generic 'home' bucket.
            match = re.search(r'(?:ubio|gem5|ha)_tc\d+_(?:node|n)(\d+)(?:_s(?:ocket)?(\d+))?', source)
            if match:
                node = node if node is not None else match[1]
                socket = socket if socket is not None else (match[2] or '0')
            if role == 'home' and 'home' in e:
                identity = e['home']
            elif role in ('home', 'ep') and node is not None and socket is not None:
                identity = node + ':' + socket
            elif role == 'cpu' and node is not None and 'cpu' in e:
                identity = node + ':' + e['cpu']
            elif role == 'cpu' and not self.strict and node is not None and socket is not None:
                # Historical adapter CPU-STATE is one aggregated socket gauge.
                role, identity = 'ep', node + ':' + socket
            elif role == 'node' and node is not None:
                identity = node
            else:
                if self.strict and e.get('final') == '1':
                    raise ValueError('snapshot lacks endpoint identity for ' + role)
                continue
            if role == 'home' and node is not None and socket is not None:
                candidates = (identity, node + ':' + socket,
                              str(int(node) * int(self.expected_config.get('sockets', 1)) + int(socket)))
                identity = next((candidate for candidate in candidates if candidate in self.expected.get('home', set())), identity)
            self.endpoint_states[(role, identity)] = e
            if self.strict and e.get('final') == '1' and identity not in self.expected.get(role, set()):
                raise ValueError('unconfigured endpoint ' + role + ' ' + identity)
            if e.get('final') == '1':
                if self.strict:
                    required = set(REQUIRED_COUNTERS[role])
                    if role == 'home' and e.get('controller') in ('ubcc', 'ha') and 'ordinary_pending' in e:
                        # Native Home snapshots expose actual stage gauges with
                        # controller-specific names; require every applicable
                        # gauge rather than inventing missing counters as zero.
                        required -= {'pending_clear', 'pending_publication', 'pending_fences', 'pending_install'}
                        required |= set(HOME_NATIVE_LIVE)
                        required |= ({'waiting_clear', 'waiting_upgrade', 'write_reservations', 'persistence_waiters'}
                                     if e['controller'] == 'ubcc' else {'install_pending', 'persistence_pending'})
                    elif role == 'ep' and 'pending_outputs' in e and 'pending_controls' in e:
                        # Native adapter owns socket transport queues; exact
                        # tracker children are included by the separate final
                        # NODE-STATE pending aggregate, not invented here.
                        required.discard('pending_children')
                        required |= {'pending_outputs', 'pending_controls', 'pending_install', 'result_ack_streams'}
                    missing = required - set(e)
                    if missing:
                        raise ValueError('incomplete final ' + role + ' gauges: ' + str(sorted(missing)))
                for name in LIVE_COUNTERS + (('pending',) if role == 'node' else ()):
                    if name in e and int(e[name], 0):
                        self.failure = 'FAIL_PROTOCOL_STALL: nonzero final ' + role + ' ' + identity + ' ' + name + '=' + e[name]

    def consume_order(self, source, line, e, now):
        self.state_endpoint(source, line, e)
        if 'tick' in e:
            stream = self.stream(source, e)
            self.stream_ticks[stream] = max(self.stream_ticks.get(stream, 0), int(e['tick'], 0))
        if '[ORDER-STATE]' in line or '[HOME-ORDER-STATE]' in line:
            self.snapshots[(source, 'ordinary', e.get('node', ''), e.get('socket', ''))] = line.rstrip()
            if int(e.get('oldest_order_age', '0'), 0) > self.stage_ticks:
                self.failure = 'FAIL_PROTOCOL_STALL: native oldest ordinary obligation exceeded fixed stage ticks ' + str(e)
        if '[OUTER-ORDER]' in line and e.get('event') in ('accept', 'cpu_return', 'cpu_cancel'):
            k = ('ordinary',) + self.identity(e, ('session', 'node', 'cpu', 'generation', 'seq'))
            if e['event'] == 'accept':
                self.roi = True
                self.pending.setdefault(k, (now, e))
            else:
                pending = self.pending.pop(k, None)
                if pending and 'tick' in e and 'tick' in pending[1] and int(e['tick']) - int(pending[1]['tick']) > self.stage_ticks:
                    raise ValueError('ordinary CPU return exceeded fixed invocation deadline')
        if '[ORDER-FENCE]' in line and 'id' in e and 'fenceId' not in e:
            # Current Sequencer native logging uses generation/id/cut/option.
            # Track its actual CPU call without pretending it supplies the
            # independent cut/child/target proof required by the final checker.
            match = re.search(r'gem5_tc\d+_node(\d+)', source)
            node = e.get('node', match[1] if match else None)
            if node is None:
                raise ValueError('native fence has no source node identity')
            k = (str(self.expected_config.get('session', '')), node) + self.identity(e, ('cpu', 'context', 'generation', 'id'))
            descriptor = self.identity(e, ('cut', 'kind', 'option'))
            previous = self.cut_descriptors.setdefault(('native',) + k, descriptor)
            if previous != descriptor:
                raise ValueError('native fence retry changed cut/kind/option')
            if e['phase'] == 'INVOKE':
                self.roi = True
                if ('native',) + k not in self.terminal_ids:
                    self.native_cuts.setdefault(k, (now, e, self.stream(source, e), int(e['tick'], 0)))
            elif e['phase'] == 'RETURN':
                pending = self.native_cuts.pop(k, None)
                if pending is None and ('native',) + k not in self.terminal_ids:
                    raise ValueError('native fence return has no corresponding invocation')
                if pending and int(e['tick'], 0) - pending[3] > self.stage_ticks:
                    raise ValueError('native fence return exceeded fixed pending cut deadline')
                if pending:
                    self.terminal_ids.add(('native',) + k)
                    self.advance(('native_fence',) + k, now)
        if '[ORDER-PHASE]' in line:
            phase = e['phase']
            if phase != self.phase:
                self.phase_times[self.phase] = now - self.phase_started
                self.phase, self.phase_started = phase, now
        if '[MONITOR-LIFECYCLE]' in line:
            k = e.get('round')
            if k is not None and k not in self.tc254_confirmed:
                self.tc254_events[k].append(e)
        if '[LLSC-CAUSE]' in line and self.expected_config.get('variant') == 'llsc-pair':
            if (e.get('node') == e.get('context') == '0' and
                    int(e.get('line', '0'), 0) & 0x7ffffff == 0x40000 and
                    e.get('event') in ('ll_return', 'sc_return', 'sc_local_reject')):
                self.tc254_events['pairs'].append(e)
        if '[ORDER-MONITOR]' in line:
            if e['round'] not in self.tc254_confirmed:
                self.tc254_guest[e['round']] = e
        if '[LITMUS_ITERATION_DONE]' in line or '[ORDER_ROUND_DONE]' in line:
            field = 'iteration' if '[LITMUS_ITERATION_DONE]' in line else 'round'
            if e.get('errors') != '0':
                self.failure = 'FAIL_OBSERVATION: logical round reported errors ' + str(e)
                return
            if e.get('tc') == '254':
                if e[field] not in self.tc254_confirmed:
                    self.tc254_done[e[field]] = e
            else:
                self.roi = True
                k = ('order', e.get('session', ''), e['tc'], e.get('stage', 'main'), e[field], e.get('role', 'coordinator'))
                self.advance(k, now)
        self.confirm_monitor_rounds(now)
        cpu_tag = '[ORDER-CPU]' in line or '[ORDER-ACCESS]' in line
        if cpu_tag:
            invocation = e.get('invocation', e.get('orderSeq'))
            if invocation is not None:
                k = ('ordinary',) + self.identity(e, ('session', 'node', 'cpu', 'contextGeneration')) + (invocation,)
                if e.get('phase') in ('INVOKE', 'REGISTER'):
                    self.roi = True
                    self.pending.setdefault(k, (now, e))
                elif e.get('phase') in ('RETURN', 'CANCEL'):
                    self.pending.pop(k, None)
        fence_tag = '[ORDER-FENCE]' in line or '[FENCE_RETURN]' in line
        if fence_tag and 'fenceId' in e:
            assembled = self.fence_snapshots.consume(e)
            if assembled is None:
                return
            e = assembled
            names = ('session', 'node', 'cpu', 'contextGeneration', 'fenceId')
            k = self.identity(e, names)
            if '[FENCE_RETURN]' in line and k in self.terminal_ids:
                # EP's compact progress alias follows the full ORDER-FENCE
                # RETURN and carries only identity+cut; it is not a second return.
                previous = self.cut_descriptors[k]
                if previous[0] != e['cutSeq'] or any(name in e and e[name] != previous[i]
                        for i, name in enumerate(('cutSeq', 'kind', 'domain', 'accessClass'))):
                    raise ValueError('compact fence return changed cut')
                if e.get('pending', '0') != '0' or e.get('retireCount', '1') != '1':
                    raise ValueError('fence return alias has live cut/duplicate retirement')
                return
            descriptor = tuple(e.get(n) for n in ('cutSeq', 'kind', 'domain', 'accessClass'))
            previous = self.cut_descriptors.setdefault(k, descriptor)
            if previous != descriptor:
                raise ValueError('retry/replay changed fence descriptor/cut ' + str(k))
            phase = e.get('phase', 'RETURN' if '[FENCE_RETURN]' in line else '')
            if phase in ('INVOKE', 'BEGIN', 'SNAPSHOT'):
                self.roi = True
                if k not in self.terminal_ids:
                    self.cuts.setdefault(k, (now, e, self.stream(source, e), int(e.get('tick', '0'), 0)))
            elif phase == 'RETURN':
                if e.get('pending') != '0' or e.get('retireCount', '1') != '1':
                    raise ValueError('fence returned with live cut/duplicate retirement')
                pending = self.cuts.pop(k, None)
                if pending is None and k not in self.terminal_ids:
                    raise ValueError('fence return has no corresponding invocation')
                if pending and int(e.get('tick', '0'), 0) - pending[3] > self.stage_ticks:
                    raise ValueError('fence return exceeded fixed pending cut deadline')
                self.terminal_ids.add(k)
                self.roi = True
                self.advance(('fence',) + k, now)
        if '[ORDER-TRANSACTION]' in line or '[ORDER-OBLIGATION]' in line:
            names = ('session', 'node', 'cpu', 'contextGeneration', 'orderSeq')
            k = self.identity(e, names) + (e.get('childId', 'parent'), e.get('kind', 'ordinary'))
            phase = e['phase']
            if phase in ('RETRY', 'REPLAY', 'ACK_DUPLICATE'):
                return
            stream = self.stream(source, e)
            tick = int(e.get('tick', '0'), 0)
            if phase in ('COMPLETE', 'CANCEL'):
                if phase == 'COMPLETE' and e.get('proof') not in (
                        'ClearAck', 'InvalidateAck', 'InstallAck', 'PublicationAck',
                        'AtomicResultAck', 'LoadComplete', 'StoreVisible'):
                    raise ValueError('ordinary transaction completion lacks terminal ACK proof')
                pending = self.transactions.pop(k, None)
                if pending and stream == pending[5][2] and tick - pending[5][1] > self.stage_ticks:
                    raise ValueError('transaction terminal arrived after fixed stage deadline')
                self.transaction_stages.pop(k, None)
            elif ('transaction',) + k not in self.terminal_ids:
                # A repeated REGISTER or bouncing stage cannot reset its first
                # entry deadline. Both per-stage and end-to-end ages are fixed.
                started = self.transaction_stages.setdefault(k, {}).setdefault(phase, (now, tick, stream))
                first = self.transactions.get(k, (now, e, stream, tick, phase, started))
                self.transactions[k] = (first[0], e, stream, first[3], phase, started)

    def confirm_monitor_rounds(self, now):
        # Reuse the causal checker. Reading separate log files in a different
        # order must not turn a guest failed-SC assertion into verified work.
        if not self.tc254_done:
            return
        from memory_order_verify import check_monitor
        for round_id, done in list(self.tc254_done.items()):
            if round_id not in self.tc254_guest:
                continue
            if self.expected_config.get('variant') == 'llsc-pair':
                guest = self.tc254_guest[round_id]
                r = int(round_id)
                successful = {e['pair_id'] for e in self.tc254_events['pairs']
                              if e['event'] == 'sc_return' and e.get('success') == '1'}
                returned = {e['pair_id'] for e in self.tc254_events['pairs'] if e['event'] == 'll_return'}
                if (len(successful & returned) < 2 * (r + 1) or
                        any(guest.get(k) != '0' for k in ('status', 'fresh_status', 'errors')) or
                        any(int(guest.get(k, '-1')) != r for k in ('old', 'value', 'fresh_old')) or
                        int(guest.get('fresh_value', '-1')) != r + 1):
                    continue
                if int(self.expected_config.get('threads', 1)) > 1:
                    b = self.tc254_b.get(round_id, {})
                    if (b.get('status') != '0' or b.get('errors') != '0' or
                            b.get('old') != round_id or b.get('value') != str(r + 1)):
                        continue
                self.roi = True
                self.advance(('order', '254', 'llsc-pair', round_id), now)
                del self.tc254_done[round_id]
                self.tc254_guest.pop(round_id)
                self.tc254_confirmed.add(round_id)
                self.logical_terminal.add(('monitor', str(self.expected_config.get('session', '0')),
                                           '254', round_id, 'main', 'coordinator'))
                self.round_terminals[round_id] = dict(session=str(self.expected_config.get('session', '0')),
                    tc='254', round=round_id, stage=done.get('stage', 'main'),
                    coordinator=dict(node='0', cpu='0'), independent=self.tc254_b.get(round_id),
                    primitive_pairs=sorted(successful & returned))
                continue
            events = [dict(e, round='0') for e in self.tc254_events[round_id]]
            guest = dict(self.tc254_guest[round_id], round='0')
            # Rebase the independently increasing data values together with the
            # round index when checking one round in isolation.
            for e in events + [guest]:
                for name in ('old', 'new', 'value', 'fresh_value'):
                    if name in e:
                        e[name] = str(int(e[name], 0) - int(round_id))
            trace = types.SimpleNamespace(config=dict(
                variant=self.expected_config.get('variant', guest.get('variant')),
                monitor=self.expected_config.get('monitor', 'token')),
                rounds=1, sockets=int(self.expected_config.get('sockets', 1)))
            trace.get = lambda tag: events if tag == 'MONITOR-LIFECYCLE' else [guest]
            try:
                check_monitor(trace)
            except (KeyError, ValueError, TypeError) as error:
                self.tc254_rejections[round_id] = str(error)
                continue  # incomplete evidence never renews the business clock
            self.roi = True
            session = events[0].get('session', self.expected_config.get('session', ''))
            self.advance(('order', session, '254', done.get('stage', 'main'),
                          round_id, done.get('role', 'coordinator')), now)
            del self.tc254_done[round_id]
            # Keep only live round evidence; completed identities already live
            # in the de-duplication set and replay cannot renew the clock.
            self.tc254_events.pop(round_id, None)
            self.tc254_guest.pop(round_id, None)
            self.tc254_confirmed.add(round_id)
            self.tc254_rejections.pop(round_id, None)

    def check(self, now, total, live=True, elapsed=None):
        if self.failure:
            return self.failure
        if (now - self.start if elapsed is None else elapsed) >= total:
            return 'FAIL_TOTAL_DEADLINE: frozen wall-clock budget exceeded'
        if not live:
            return None  # drain/backlog is observation time, not protocol age
        if not self.roi and now - self.start >= self.startup:
            return 'FAIL_OBSERVATION: no ROI/business events before startup deadline'
        # Guest calls can be between Home primitive attempts: keep ROI live
        # until all processes exit, not only while a wire K is outstanding.
        if self.roi and now - self.last >= self.stall:
            return 'FAIL_LIVENESS_STALL: ROI unfinished; no new logical return/round for 120s (tick/RETRY/REPLAY/LL/failed-SC ignored)'
        for k, (start, state) in self.pending.items():
            if now - start >= self.stall:
                return 'FAIL_THREAD_STARVATION: pending invocation exceeded 120s ' + str((k, state))
        for k, (start, state) in self.thread_pending.items():
            if now-start>=self.stall:
                return 'FAIL_THREAD_STARVATION: logical invocation (LL/retry loop) exceeded 120s '+str((k,state))
        for k, (start, state, stream, tick) in self.cuts.items():
            if now - start >= self.stage_seconds or self.stream_ticks.get(stream, tick) - tick > self.stage_ticks:
                return 'FAIL_PROTOCOL_STALL: PE pending cut exceeded fixed age ' + str((k, state))
        for k, (start, state, stream, tick) in self.native_cuts.items():
            if now - start >= self.stage_seconds or self.stream_ticks.get(stream, tick) - tick > self.stage_ticks:
                return 'FAIL_PROTOCOL_STALL: native PE pending cut exceeded fixed age ' + str((k, state))
        for k, (start, state, stream, tick, phase, entered) in self.transactions.items():
            if (now - start >= self.stall or now - entered[0] >= self.stage_seconds or
                    self.stream_ticks.get(entered[2], entered[1]) - entered[1] > self.stage_ticks):
                return 'FAIL_PROTOCOL_STALL: ordinary transaction/ACK/data/publication/Clear fixed stage deadline ' + str((k, phase, state))
        return None

    def missing_endpoints(self):
        return {role: sorted(ids - {identity for (r, identity), e in self.endpoint_states.items()
                                   if r == role and (not self.strict or e.get('final') == '1')})
                for role, ids in self.expected.items()}

    def finish_rejections(self):
        errors = [self.failure] if self.failure else []
        if self.pending or self.thread_pending or self.oldest or self.transactions or self.cuts or self.native_cuts or self.turns or self.queued:
            errors.append('FAIL_PROTOCOL_STALL: exited with live CPU/requester/Home/cut/turn obligations')
        if self.tc254_done:
            errors.append('FAIL_OBSERVATION: unverified TC254 completed rounds lack full lifecycle evidence')
        if self.fence_snapshots.pending:
            errors.append('FAIL_OBSERVATION: incomplete fence snapshot chunks')
        if not self.expected:
            errors.append('FAIL_OBSERVATION: missing explicit expected endpoint topology')
        missing = {k: v for k, v in self.missing_endpoints().items() if v}
        if missing:
            errors.append('FAIL_OBSERVATION: missing endpoint exit snapshots ' + str(missing))
        for (role, identity), state in self.endpoint_states.items():
            for name in LIVE_COUNTERS + (('pending',) if role == 'node' else ()):
                if name in state and int(state[name], 0):
                    errors.append('FAIL_PROTOCOL_STALL: undrained ' + role + ' ' + identity + ' ' + name + '=' + state[name])
        return errors

    def finish(self):
        errors = self.finish_rejections()
        return errors[0] if errors else None

    def snapshot(self, status):
        return dict(status=status, business=self.business, pending=list(self.pending.values()),
                    thread_pending=[dict(identity=k, started=v[0], state=v[1]) for k,v in self.thread_pending.items()],
                    unconfirmed_rounds=self.tc254_done, confirmed_rounds=sorted(self.tc254_confirmed),
                    lifecycle_rejections=self.tc254_rejections,
                    round_terminal_receipts=self.round_terminals,
                    finish_rejections=self.finish_rejections(),
                    oldest=list(self.oldest.values()), snapshots=list(self.snapshots.values()),
                    turns=list(self.turns.values()),queued=list(self.queued.values()),
                    transactions=list(self.transactions.values()), cuts=list(self.cuts.values()),
                    native_cuts=list(self.native_cuts.values()),
                    missing_endpoints=self.missing_endpoints(),
                    endpoint_states=[dict(role=k[0], identity=k[1], state=v) for k, v in self.endpoint_states.items()],
                    phase=self.phase, phase_seconds=self.phase_times,
                    recent=list(self.recent))


class LogReader:
    """Keep byte offsets and inode receipts; stop means writers have exited."""
    def __init__(self, paths, progress, byte_budget=256 * 1024, decoded_budget=1024 * 1024):
        self.paths, self.progress = paths, progress
        self.offsets, self.fragments, self.receipts = {}, {}, {}
        self.decoders = {}
        self.byte_budget = byte_budget
        self.decoded_budget = decoded_budget
        self.compressed_pending = {}
        self.consumed_bytes = 0
        self.last_consumed = time.monotonic()
        self.clock = progress.start
        self.last_scan_end = time.monotonic()
        self.caught_up = False
        self.backlog_since = None
        self.max_lag_bytes = 0
        self.scan_seconds = 0

    def snapshot(self):
        return {key: dict(device=r[0], inode=r[1], size=r[2], offset=r[3],
                         fragment=str(self.fragments[key].record()) if key in self.fragments else '',
                         fragment_bytes=self.fragments[key].size if key in self.fragments else 0,
                         lagBytes=max(0, r[2] - r[3]))
                for key, r in self.receipts.items()}

    def scan(self):
        started = time.monotonic()
        if self.caught_up:
            self.clock += started - self.last_scan_end
        receipts = {}
        for path in sorted(self.paths()):
            key = str(path)
            try:
                with path.open('rb') as stream:
                    st = os.fstat(stream.fileno())
                    old = self.receipts.get(key)
                    if old and (old[:2] != (st.st_dev, st.st_ino) or
                                st.st_size < self.offsets[key]):
                        raise ValueError('protocol log replaced/truncated: ' + key)
                    stream.seek(self.offsets.get(key, 0))
                    fragment = self.fragments.get(key, Accumulator())
                    # A scan consumes the size at open, never chases a writer.
                    remaining = min(self.byte_budget, st.st_size - stream.tell())
                    decoded_remaining = self.decoded_budget
                    data = self.compressed_pending.pop(key, b'')
                    decoder = self.decoders.setdefault(key, zlib.decompressobj(31)) if key.endswith('.oev.gz') else None
                    # Bound decompressed WORK per file too. One 64-KiB highly
                    # compressed frame must not monopolize all reader endpoints.
                    while decoder and data and decoded_remaining:
                        decoded = decoder.decompress(data, min(64 * 1024, decoded_remaining))
                        data = decoder.unconsumed_tail
                        decoded_remaining -= len(decoded)
                        self.consumed_bytes += len(decoded)
                        for line in fragment.feed(decoded):
                            self.progress.consume(key, line, self.clock)
                    while remaining:
                        if decoder and not decoded_remaining: break
                        block = stream.read(min(64 * 1024, remaining))
                        if not block:
                            raise ValueError('protocol log truncated during scan: ' + key)
                        remaining -= len(block)
                        if key.endswith('.oev.gz'):
                            # Bounded output even for a highly compressible frame.
                            data = block
                            while data and decoded_remaining:
                                decoded = decoder.decompress(data, min(64 * 1024, decoded_remaining))
                                data = decoder.unconsumed_tail
                                decoded_remaining -= len(decoded)
                                self.consumed_bytes += len(decoded)
                                for line in fragment.feed(decoded):
                                    self.progress.consume(key, line, self.clock)
                        else:
                            self.consumed_bytes += len(block)
                            for line in fragment.feed(block):
                                self.progress.consume(key, line, self.clock)
                    self.fragments[key] = fragment
                    self.offsets[key] = stream.tell()
                    receipts[key] = (st.st_dev, st.st_ino, st.st_size, self.offsets[key])
                    if data: self.compressed_pending[key] = data
            except OSError as error:
                raise ValueError('cannot read protocol log: ' + key) from error
        if set(self.receipts) - set(receipts):
            raise ValueError('protocol log disappeared before stable EOF')
        self.receipts = receipts
        lag = sum(max(0, r[2] - r[3]) for r in receipts.values())
        self.max_lag_bytes = max(self.max_lag_bytes, lag)
        self.caught_up = lag == 0 and not self.compressed_pending
        self.last_scan_end = time.monotonic()
        self.scan_seconds = self.last_scan_end - started
        if self.caught_up:
            self.backlog_since = None
        elif self.backlog_since is None:
            self.backlog_since = started
        return dict(receipts)

    def drain(self, timeout=1200):
        previous = None
        deadline = time.monotonic() + timeout
        self.caught_up = False
        while time.monotonic() < deadline:
            current = self.scan()
            if current == previous and self.caught_up:
                for key, fragment in self.fragments.items():
                    if key in self.decoders and not self.decoders[key].eof:
                        raise ValueError('incomplete/checksum-missing compressed evidence: ' + key)
                    if fragment.size:
                        self.progress.consume(key, fragment.record(), self.clock)
                self.fragments.clear()
                return current
            previous = current
            if self.caught_up:
                time.sleep(.05)
        raise ValueError('protocol logs did not reach stable EOF after stop')


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--logs', type=pathlib.Path, required=True)
    p.add_argument('--guest', type=pathlib.Path, required=True)
    p.add_argument('--tc', type=int, required=True)
    p.add_argument('--total', type=int, required=True)
    p.add_argument('--manifest', type=pathlib.Path)
    p.add_argument('--nodes', type=int, default=int(os.environ.get('M1_NUM_NODES', '0')))
    p.add_argument('--sockets', type=int, default=int(os.environ.get('M1_NUM_SOCKETS', '1')))
    p.add_argument('--cpus-per-node', type=int, default=4)
    p.add_argument('--stage-ticks', type=int, default=3000000000)
    p.add_argument('--stage-seconds', type=int, default=120)
    p.add_argument('--startup', type=int, default=120)
    p.add_argument('--observation-timeout', type=int, default=1200)
    args = p.parse_args()
    out = args.logs / f'watchdog_tc{args.tc}.json'
    stop = args.logs / f'watchdog_tc{args.tc}.stop'
    config = json.loads(args.manifest.read_text()) if args.manifest else {}
    if args.nodes:
        config.setdefault('nodes', args.nodes)
    config.setdefault('sockets', args.sockets)
    config.setdefault('cpus_per_node', args.cpus_per_node)
    config.setdefault('strict', args.tc == 254 or 256 <= args.tc <= 264)
    config.setdefault('tc', args.tc)
    # Historical M1/M2 logs contain Home and aggregate socket requester states;
    # their checker still owns guest CPU/node round completion, unchanged.
    if not config['strict']:
        config.setdefault('cpus', [])
        config.setdefault('nodes_expected', [])
    progress = Progress(time.monotonic(), expected=config,
                        stage_ticks=args.stage_ticks, stage_seconds=args.stage_seconds,
                        startup=args.startup)
    if not config['strict']:
        if progress.expected:
            progress.expected['node'] = set()
    reader = LogReader(lambda: list(args.logs.glob(f'*tc{args.tc}_*/*.log')) +
                       list(args.logs.glob(f'*tc{args.tc}_*/*.oev.gz')) + list(args.logs.glob('*.oev.gz')) +
                       list(args.guest.glob('node*/simout_n*')), progress)
    while True:
        now = time.monotonic()
        stopped = False
        receipts = None
        before = reader.consumed_bytes
        try:
            reader.scan()
            if reader.consumed_bytes > before:
                reader.last_consumed = time.monotonic()
            stopped = stop.exists()
            if stopped:
                receipts = reader.drain(args.observation_timeout)
        except ValueError as error:
            progress.failure = 'FAIL_OBSERVATION: ' + str(error)
        # Flush tails a second time before declaring any live wall timeout.
        failure = progress.check(reader.clock, args.total, live=reader.caught_up and not stopped,
                                 elapsed=time.monotonic() - progress.start)
        if failure and not progress.failure and not stopped:
            reader.scan()
            failure = progress.check(reader.clock, args.total, live=reader.caught_up,
                                     elapsed=time.monotonic() - progress.start)
        # A consuming reader is not a stuck DUT. Only a reader with no actual
        # decompression/parse work for its independent deadline is tooling ERROR.
        if reader.backlog_since is not None and time.monotonic() - reader.last_consumed >= args.observation_timeout:
            failure = 'FAIL_OBSERVATION_BACKLOG: reader made no consumption progress'
        if failure:
            out.write_text(json.dumps(dict(progress.snapshot(failure), files=reader.snapshot(), stable_eof=receipts), indent=2))
            print(f'[PROTOCOL-WATCHDOG] {failure}', flush=True)
            return 1
        if stopped:
            failure = progress.finish()
            if failure:
                out.write_text(json.dumps(dict(progress.snapshot(failure), files=reader.snapshot(), stable_eof=receipts),indent=2))
                print('[PROTOCOL-WATCHDOG] '+failure,flush=True)
                return 1
            out.write_text(json.dumps(dict(progress.snapshot('PASS_WATCHDOG'),
                                          stable_eof=receipts), indent=2))
            print(f'[PROTOCOL-WATCHDOG] PASS business={progress.business}', flush=True)
            return 0
        snapshot = dict(progress.snapshot('RUNNING'), files=reader.snapshot(),
                        observed_monotonic=time.monotonic(), caught_up=reader.caught_up,
                        max_lag_bytes=reader.max_lag_bytes, consumed_bytes=reader.consumed_bytes,
                        last_consumed=reader.last_consumed)
        tmp = out.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(snapshot, indent=2))
        tmp.replace(out)
        time.sleep(5 if reader.caught_up else .01)


if __name__ == '__main__':
    raise SystemExit(main())
