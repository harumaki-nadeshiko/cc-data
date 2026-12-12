"""Injected architecture and causal-history gates (execution is Docker-only)."""
import collections
import copy
import json
import unittest
from unittest import mock

from memory_order_verify import (TABLE, allowed_outcomes, check_fence_history,
    check_monitor, check_queue, check_relay, check_single_model, check_store_history, model_errors, verify)
from protocol_watchdog import REQUIRED_COUNTERS
from litmus.verify_model import enumerate_states, official_gate


def record(tag, **values):
    return '[' + tag + '] ' + ' '.join('%s=%s' % item for item in values.items())


def exit_lines(nodes=2, sockets=1, cpus=None):
    cpus = cpus or {n: [0] for n in range(nodes)}
    result = []
    for node in range(nodes):
        result.append(record('NODE-STATE', node=node, final=1, pending=0))
        for socket in range(sockets):
            result.append(record('HOME-STATE', node=node, socket=socket,
                                 home=node * sockets + socket, final=1,
                                 **dict.fromkeys(REQUIRED_COUNTERS['home'], 0)))
            result.append(record('EP-STATE', node=node, socket=socket, final=1,
                                 **dict.fromkeys(REQUIRED_COUNTERS['ep'], 0)))
        for cpu in cpus[node]:
            result.append(record('CPU-STATE', node=node, cpu=cpu, final=1,
                                 **dict.fromkeys(REQUIRED_COUNTERS['cpu'], 0)))
    return result


def fixture(tc=256, variant='relaxed', domain='split-ISH', rounds=1, sockets=1):
    roles = 4 if tc == 259 else 3 if tc == 263 else 1 if tc == 254 else 2
    mapping = [(role, role % 2, (role // 2 if sockets == 2 else 0),
                (2 * (role // 2) if sockets == 2 else role // 2)) for role in range(roles)]
    cpus = {n: list(range(4)) for n in range(2)}
    config = dict(tc=tc, variant=variant, domain=domain, rounds=rounds, seed=0,
                  nodes=2, sockets=sockets, roles=roles, monitor='token',
                  role_map=','.join(':'.join(map(str, p)) for p in mapping),
                  expected_cpus=','.join('%d:%d' % (n, c) for n in cpus for c in cpus[n]),
                  expected_homes=','.join(str(i) for i in range(2 * sockets)))
    lines = [record('ORDER-LAUNCH', **config)]
    for role, node, socket, cpu in mapping:
        meta = {k: v for k, v in config.items() if k in ('tc', 'variant', 'domain', 'rounds', 'seed', 'roles', 'nodes', 'sockets')}
        lines += [record('ORDER-META', **meta, role=role, node=node, thread=cpu),
                  record('ORDER-ROLE', tc=tc, role=role, node=node, socket=socket,
                         cpu=cpu, thread=cpu, cpu_model='o3')]
    for node in cpus:
        for cpu in cpus[node]:
            is_role = any(n == node and c == cpu for _, n, _, c in mapping)
            lines.append(record('ORDER-RESULT' if is_role else 'ORDER-WORKER-RESULT', tc=tc, node=node, thread=cpu,
                                completed=rounds, forbidden=0, errors=0))
        lines.append(record('PHASE', node=node, phase='done', status='done'))
    lines += exit_lines(sockets=sockets, cpus=cpus)
    return config, lines


def litmus_fixture(tc, outcome, variant='relaxed', domain='split-ISH', rounds=1, sockets=1):
    config, lines = fixture(tc, variant, domain, rounds, sockets)
    for iteration in range(rounds):
        lines += [record('LITMUS-RESULT', tc=tc, iteration=iteration, **dict(zip('abcd', outcome))),
                  record('LITMUS_ITERATION_DONE', tc=tc, iteration=iteration, errors=0),
                  record('ORDER-ADDRESS', tc=tc, iteration=iteration, x_home=iteration % 2,
                         y_home=(iteration + 1) % 2, socket=iteration % sockets, owner=1)]
    return config, lines


class LitmusTests(unittest.TestCase):
    def verify_fixture(self, lines):
        with mock.patch.dict('os.environ', {}, clear=True):
            return verify(int(lines[0].split('tc=')[1].split()[0]), lines, require_model=False)

    def test_all_four_allowed_weak_focuses_are_positive(self):
        for tc, program in TABLE['programs'].items():
            with self.subTest(tc=tc):
                _, lines = litmus_fixture(int(tc), program['focus'])
                self.assertTrue(self.verify_fixture(lines)[0], self.verify_fixture(lines)[1])

    def test_all_ordered_variants_forbid_focus_and_allow_other_values(self):
        for tc, program in TABLE['programs'].items():
            for variant in TABLE['variants'][1:]:
                for domain in (('split-ISH', 'wide-ISH') if variant.endswith('-ish') else ('split-ISH',)):
                    if domain == 'split-ISH' and variant.endswith('-ish'):
                        continue
                    with self.subTest(tc=tc, variant=variant, domain=domain):
                        _, bad = litmus_fixture(int(tc), program['focus'], variant, domain)
                        self.assertIn('forbidden', self.verify_fixture(bad)[1])
                        _, good = litmus_fixture(int(tc), program['ordered'][0], variant, domain)
                        self.assertTrue(self.verify_fixture(good)[0], self.verify_fixture(good)[1])

    def test_split_ish_preserves_cross_node_weak_outcomes(self):
        for tc, program in TABLE['programs'].items():
            for variant in ('dmb-ish', 'dsb-ish'):
                _, lines = litmus_fixture(int(tc), program['focus'], variant)
                self.assertTrue(self.verify_fixture(lines)[0], self.verify_fixture(lines)[1])
                self.assertNotIn(tuple(program['focus']), allowed_outcomes(int(tc), variant, 'split-ISH', [0] * program['roles']))

    def test_allowed_focus_need_not_appear(self):
        _, lines = litmus_fixture(257, (1, 1), rounds=3)
        self.assertTrue(self.verify_fixture(lines)[0])

    def test_missing_round_role_terminal_and_endpoint_are_negative(self):
        _, base = litmus_fixture(259, (0, 0, 0, 0), rounds=2)
        for tag in ('LITMUS-RESULT', 'LITMUS_ITERATION_DONE', 'ORDER-ROLE', 'ORDER-META',
                    'ORDER-RESULT', 'CPU-STATE', 'EP-STATE', 'HOME-STATE', 'NODE-STATE', 'PHASE'):
            with self.subTest(tag=tag):
                lines = list(base)
                lines.pop(next(i for i, s in enumerate(lines) if '[' + tag + ']' in s))
                self.assertFalse(self.verify_fixture(lines)[0])

    def test_duplicate_iteration_and_out_of_range_values_are_negative(self):
        _, lines = litmus_fixture(256, (2, 0))
        self.assertFalse(self.verify_fixture(lines)[0])
        _, lines = litmus_fixture(256, (0, 0))
        lines.append(next(s for s in lines if '[LITMUS-RESULT]' in s))
        self.assertFalse(self.verify_fixture(lines)[0])

    def test_requester_pending_grant_not_hidden_by_zero_homes(self):
        _, lines = litmus_fixture(256, (0, 0))
        index = next(i for i, s in enumerate(lines) if '[EP-STATE]' in s)
        lines[index] = lines[index].replace('pending_grants=0', 'pending_grants=1')
        self.assertIn('pending_grants', self.verify_fixture(lines)[1])

    def test_iriw_four_physical_socket_roles(self):
        _, lines = litmus_fixture(259, (1, 1, 1, 1), sockets=2)
        self.assertTrue(self.verify_fixture(lines)[0], self.verify_fixture(lines)[1])
        role = next(i for i, s in enumerate(lines) if '[ORDER-ROLE]' in s and 'role=3 ' in s)
        lines[role] = lines[role].replace('socket=1', 'socket=0')
        self.assertFalse(self.verify_fixture(lines)[0])

    def test_model_receipt_is_required_by_default(self):
        _, lines = litmus_fixture(256, (0, 0))
        with mock.patch.dict('os.environ', {}, clear=True), mock.patch('memory_order_verify.model_errors', return_value=['pinned herd UNVERIFIED']):
            self.assertIn('UNVERIFIED', verify(256, lines)[1])
        self.assertTrue(model_errors('/missing/pinned/herd/receipt.json'))

    def test_full_herd_states_are_parsed_not_just_focus_verdict(self):
        output = 'Test SB Allowed\nStates 3\n0:X0=0; 1:X0=1;\n0:X0=1; 1:X0=0;\n0:X0=1; 1:X0=1;\nNo\nWitnesses\nPositive: 0 Negative: 3\nObservation SB Never 0 3\n'
        self.assertEqual(enumerate_states(output, ['0:X0', '1:X0']), {(0, 1), (1, 0), (1, 1)})
        with self.assertRaises(ValueError):
            enumerate_states(output.replace('States 3', 'States 4'), ['0:X0', '1:X0'])

    def test_herd_scope_assumption_is_only_accepted_for_full_domain_ish(self):
        gate = official_gate()
        output = ('Test MP Allowed\nStates 1\n1:X0=1; 1:X1=1;\nNo\n'
                  'Flag Assuming-common-inner-shareable-domain\nObservation MP Never 0 1\n')
        for name in ('tc256-dmb-ish.litmus', 'tc256-dsb-ish.litmus',
                     'tc256-dmb-osh.litmus', 'tc256-dsb-osh.litmus'):
            self.assertEqual(gate.enumerate_states(output, ['1:X0', '1:X1'],
                             gate.program_flags(name)), [[1, 1]])
        for name in ('tc256-ar.litmus', 'tc256-dmb-sy.litmus'):
            with self.assertRaises(gate.GateError):
                gate.enumerate_states(output, ['1:X0', '1:X1'], gate.program_flags(name))
        for flag in ('Undef', 'Loop', 'Flag Unexpected'):
            with self.assertRaises(gate.GateError):
                gate.enumerate_states(output + flag + '\n', ['1:X0', '1:X1'],
                                      gate.program_flags('tc256-dmb-ish.litmus'))


class EvidenceTrace:
    def __init__(self, tc, variant, stages=('main',), rounds=1):
        self.tc, self.rounds, self.nodes, self.sockets = tc, rounds, 2, 1
        self.config = dict(variant=variant, domain='split-ISH', monitor='token')
        self.records = collections.defaultdict(list)
        self._stages = stages
        self.role_pes = {(0, 0), (1, 0), (0, 1)} if tc == 263 else {(0, 0), (1, 0)}

    def get(self, tag):
        return self.records[tag]

    def stages(self):
        return self._stages

    def pe(self, e):
        return int(e['node']), int(e.get('thread', e.get('cpu', '0')))


def event(phase, tick, **values):
    base = dict(session='1', node='0', socket='0', cpu='0', context='0', contextGeneration='1',
                llK='10', line='4096', token='11', epoch='12', round='0', phase=phase,
                tick=str(tick), eventSeq=str(tick), clockAligned='1')
    base.update({k: str(v) for k, v in values.items()})
    return base


def monitor_trace():
    t = EvidenceTrace(254, 'drain')
    t.records['ORDER-MONITOR'] = [dict(round='0', status='1', fresh_status='0', old='0', value='0', fresh_value='1', errors='0')]
    t.records['MONITOR-LIFECYCLE'] = [event('LL_ISSUE', 1), event('LL_RETURN', 2),
        event('DRAIN_BEGIN', 3, origin='drain'), event('CONTEXT_CLEAR', 4, nextGeneration=2),
        event('RELEASE_SEND', 5, reason='drain'), event('RELEASE_ACK', 6, pending_release=0),
        event('DRAIN_END', 7, pending_release=0), event('RESUME', 8),
        event('OLD_SC_RETURN', 9, success=0, didWrite=0, old=0, new=0),
        event('FRESH_LL_RETURN', 10, contextGeneration=2, llK=20, token=21, epoch=22, old=0),
        event('FRESH_SC_RETURN', 11, contextGeneration=2, llK=20, token=21, epoch=22, success=1, didWrite=1, old=0, new=1)]
    return t


def migration_trace():
    t = monitor_trace()
    t.config['variant'] = 'migration'
    t.sockets = 2
    phases = {e['phase']: e for e in t.get('MONITOR-LIFECYCLE')}
    # Real source suspend clears the reservation before entering m5.drain.
    phases['CONTEXT_CLEAR'].update(tick='3', eventSeq='3')
    phases['DRAIN_BEGIN'].update(tick='4', eventSeq='4')
    phases['RELEASE_SEND']['reason'] = 'migration'
    phases['RESUME'].update(tick='9', eventSeq='9', cpu='2', socket='1')
    phases['OLD_SC_RETURN'].update(tick='10', eventSeq='10', executionCpu='2', executionSocket='1')
    phases['FRESH_LL_RETURN'].update(tick='11', eventSeq='11', cpu='2', socket='1')
    phases['FRESH_SC_RETURN'].update(tick='12', eventSeq='12', cpu='2', socket='1')
    t.get('MONITOR-LIFECYCLE').append(event('MIGRATION', 8, origin='takeover',
        old_cpu=0, new_cpu=2, old_socket=0, new_socket=1))
    return t


def fence_trace(scope=False):
    stages = ('ish', 'osh', 'sy') if scope else ('publication', 'invalidate', 'clear', 'install')
    t = EvidenceTrace(264 if scope else 260, 'split-ISH' if scope else 'dsb-osh', stages)
    for index, stage in enumerate(stages):
        offset = 100 * index
        access_ids = []
        for seq, kind in enumerate(('store', 'store', 'load', 'atomic'), 1):
            seq += index * 4
            home = 0 if scope and stage == 'ish' else seq % 2
            child_kind = stage if not scope else 'publication'
            child = str(seq)
            access = event('ARCH', offset + 1, orderSeq=seq, kind=kind, home=home,
                           targetNode=home, acquire=int(kind == 'load'), children=child, line=4096 + seq * 64)
            t.records['ORDER-ACCESS'].append(access)
            access_ids.append('1:0:0:1:' + str(seq))
            for phase, tick in [('REGISTER', 2), ('COMPLETE', 8)]:
                proof = {'publication': 'PublicationAck', 'invalidate': 'InvalidateAck', 'clear': 'ClearAck', 'install': 'InstallAck'}.get(stage, 'PublicationAck')
                t.records['ORDER-OBLIGATION'].append(event(phase, offset + tick, orderSeq=seq,
                    childId=child, kind=child_kind, proof=proof, injected=1, delayTicks=5))
        # Each fence uses the same PE stream; the actual snapshot includes all
        # prior cut predecessors, including already terminal ones.
        selected = [a for a in t.records['ORDER-ACCESS'] if not (scope and stage == 'ish' and a['targetNode'] != '0')]
        targets = ','.join(sorted({a['home'] for a in selected}))
        fields = dict(fenceId=index + 1, cutSeq=4 * (index + 1), kind='dsb', domain=stage if scope else 'osh',
                      accessClass='all', stage=stage, pending=0, retireCount=1, unrelatedProgress=1)
        for phase, tick in [('BEGIN', 3), ('SNAPSHOT', 4), ('RETURN', 9), ('REGISTER_RETIRE', 10)]:
            t.records['ORDER-FENCE'].append(event(phase, offset + tick, **fields,
                accesses=','.join(':'.join(a[n] for n in ('session', 'node', 'cpu', 'contextGeneration', 'orderSeq')) for a in selected),
                targets=targets, elided='-'))
        if scope:
            t.records['ORDER-SCOPE'].append(event('SNAPSHOT', offset + 4, fenceId=index + 1,
                coveredNodes='0' if stage == 'ish' else '0,1', targets=targets,
                unrelatedProgress=1, unrelatedPending=1, collectiveParticipants=1, postCutWaited=0))
    return t


class CausalEvidenceTests(unittest.TestCase):
    def single_model_trace(self, tc=254):
        t = EvidenceTrace(tc, 'drain' if tc == 254 else 'split-ISH')
        t.config.update(dict.fromkeys(('setup_cpu', 'measurement_cpu', 'final_cpu',
                                      'setup_cpu_model', 'measurement_cpu_model', 'final_cpu_model'), 'o3'))
        t.config.update(switches_expected='0', threads='1')
        t.lines = []
        for marker in ('PROCESS-MANIFEST-INSTANTIATED', 'PROCESS-MANIFEST-FINAL'):
            for node in range(2):
                e = dict(tc=tc, node=node, cpu_model='o3', hybrid_enabled=False,
                         actual_cpu_models=['ArmO3CPU'] * 4, switches_expected=0,
                         actual_cpu_types=['BaseO3CPU'] * 4,
                         switches_observed=0, order_controls_complete=True,
                         **{k: v for k, v in t.config.items() if k.endswith('_cpu') or k.endswith('_model')})
                t.lines.append('[' + marker + '] ' + json.dumps(e))
        if tc == 264:
            t.records['ORDER-CPU-PRECHECK'] = [dict(node=str(n), cpu='0', cpu_model='o3',
                instructions='6', marker='2', switches='0', errors='0') for n in range(2)]
        else:
            t.records['ORDER-COLD'] = [dict(phase='cold', cpu_model='o3', round='1', status='0')]
            t.records['ORDER-CONTROL'] = [
                dict(event('drain-begin', 1, round='1', node='0', cpu='0'),
                     event='drain-begin', phase='cold'),
                dict(event('drain-closed', 2, round='1', node='0', cpu='0'),
                     event='drain-closed'),
                dict(event('resume', 3, round='1', node='0', cpu='0'), event='resume'),
                dict(event('activate', 4, round='1', node='0', cpu='0'), event='activate'),
                dict(event('drain-end', 5, round='1', node='0', cpu='0'), event='drain-end'),
            ]
        return t

    def test_all_o3_zero_switch_actual_endpoints_are_legal(self):
        for tc in (254, 264):
            check_single_model(self.single_model_trace(tc))

    def test_single_model_rejects_label_mismatch_switch_takeover_or_missing_endpoint(self):
        for change in ('label', 'actual', 'switch', 'takeover', 'endpoint'):
            t = self.single_model_trace(264)
            if change == 'label':
                t.config['setup_cpu'] = 'timing'
            elif change == 'endpoint':
                t.lines.pop()
            elif change == 'takeover':
                t.get('ORDER-CPU-PRECHECK')[0]['takeover'] = '1'
            else:
                e = json.loads(t.lines[-1].split('] ', 1)[1])
                if change == 'actual':
                    e['actual_cpu_models'][0] = 'ArmTimingSimpleCPU'
                else:
                    e['switches_observed'] = 1
                t.lines[-1] = '[PROCESS-MANIFEST-FINAL] ' + json.dumps(e)
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_single_model(t)

    def test_lifecycle_controls_required_and_pair_forbidden(self):
        removed = {'cold': 'drain-begin', 'drain': 'drain-closed',
                   'resume': 'resume', 'activate': 'activate'}
        for change, event_name in removed.items():
            t = self.single_model_trace()
            controls = t.get('ORDER-CONTROL')
            if change == 'cold':
                t.records['ORDER-CONTROL'] = []
            else:
                t.records['ORDER-CONTROL'] = [e for e in controls if e.get('event') != event_name]
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_single_model(t)
        t = self.single_model_trace()
        t.config['variant'] = 'llsc-pair'
        t.get('ORDER-CONTROL').append(dict(event='drain-begin'))
        with self.assertRaises(ValueError):
            check_single_model(t)

    def test_context_switch_preserves_independent_b_reservation(self):
        t = monitor_trace()
        t.config['variant'] = 'context'
        events = t.get('MONITOR-LIFECYCLE')
        events[2].update(phase='CONTEXT_SWITCH', origin='threadcontext')
        events[4]['reason'] = 'context'
        t.records['MONITOR-LIFECYCLE'] = [e for e in events if e['phase'] not in ('DRAIN_END', 'RESUME')]
        t.get('MONITOR-LIFECYCLE').extend([
            event('B_LL_RETURN', 5, cpu=1, context=1, llK=30, token=31, epoch=32, line=8192),
            event('B_SC_RETURN', 8, cpu=1, context=1, llK=30, token=31, epoch=32, line=8192, success=1)])
        check_monitor(t)
        t.get('MONITOR-LIFECYCLE')[-1]['success'] = '0'
        with self.assertRaisesRegex(ValueError, 'independent B'):
            check_monitor(t)

    def test_pending_ll_late_return_cannot_install_old_monitor(self):
        t = monitor_trace()
        t.config['variant'] = 'pending-ll'
        events = t.get('MONITOR-LIFECYCLE')
        events[2].update(phase='CONTEXT_SWITCH', origin='threadcontext')
        events[4]['reason'] = 'pending-ll'
        t.records['MONITOR-LIFECYCLE'] = [e for e in events if e['phase'] not in ('LL_RETURN', 'DRAIN_END', 'RESUME')]
        t.get('MONITOR-LIFECYCLE').append(event('LL_PENDING', 2, installed=0))
        t.get('MONITOR-LIFECYCLE').append(event('LATE_LL_RETURN', 7, installed=0))
        check_monitor(t)
        t.get('MONITOR-LIFECYCLE').extend([
            event('LL_ISSUE', 0, llK=99),
            event('LL_RETURN', 1, llK=99, installed=1)])
        check_monitor(t)
        t.get('MONITOR-LIFECYCLE').pop()
        with self.assertRaises(ValueError):
            check_monitor(t)
        t.get('MONITOR-LIFECYCLE').pop()
        t.get('MONITOR-LIFECYCLE')[-1]['installed'] = '1'
        with self.assertRaisesRegex(ValueError, 'revived'):
            check_monitor(t)

    def test_migration_old_sc_retains_source_identity_and_executes_at_destination(self):
        t = migration_trace()
        check_monitor(t)
        next(e for e in t.get('MONITOR-LIFECYCLE') if e['phase'] == 'MIGRATION')['new_socket'] = '0'
        next(e for e in t.get('MONITOR-LIFECYCLE') if e['phase'] == 'FRESH_LL_RETURN')['socket'] = '0'
        next(e for e in t.get('MONITOR-LIFECYCLE') if e['phase'] == 'FRESH_SC_RETURN')['socket'] = '0'
        next(e for e in t.get('MONITOR-LIFECYCLE') if e['phase'] == 'OLD_SC_RETURN')['executionSocket'] = '0'
        next(e for e in t.get('MONITOR-LIFECYCLE') if e['phase'] == 'RESUME')['socket'] = '0'
        with self.assertRaisesRegex(ValueError, 'socket0-to-socket1'):
            check_monitor(t)

    def test_migration_rejects_fabricated_early_transfer_and_incomplete_drain(self):
        for phase, tick in [('MIGRATION', 2), ('DRAIN_END', 9), ('RESUME', 7), ('RELEASE_ACK', 8)]:
            t = migration_trace()
            next(e for e in t.get('MONITOR-LIFECYCLE') if e['phase'] == phase).update(tick=str(tick), eventSeq=str(tick))
            with self.subTest(phase=phase), self.assertRaises(ValueError):
                check_monitor(t)

    def test_migration_rejects_missing_transfer_drain_resume_or_execution_proof(self):
        for phase in ('MIGRATION', 'CONTEXT_CLEAR', 'DRAIN_BEGIN', 'DRAIN_END', 'RESUME', 'RELEASE_ACK'):
            t = migration_trace()
            t.records['MONITOR-LIFECYCLE'] = [e for e in t.get('MONITOR-LIFECYCLE') if e['phase'] != phase]
            with self.subTest(phase=phase), self.assertRaises(ValueError):
                check_monitor(t)
        for field in ('executionCpu', 'executionSocket'):
            t = migration_trace()
            del next(e for e in t.get('MONITOR-LIFECYCLE') if e['phase'] == 'OLD_SC_RETURN')[field]
            with self.subTest(field=field), self.assertRaises(KeyError):
                check_monitor(t)

    def test_migration_rejects_relabelled_old_sc_or_fresh_source_endpoint(self):
        for phase, field, value in [('OLD_SC_RETURN', 'cpu', '2'), ('OLD_SC_RETURN', 'contextGeneration', '2'),
                                    ('OLD_SC_RETURN', 'executionCpu', '0'), ('FRESH_LL_RETURN', 'cpu', '0'),
                                    ('DRAIN_END', 'pending_release', '1'), ('MIGRATION', 'llK', '999')]:
            t = migration_trace()
            next(e for e in t.get('MONITOR-LIFECYCLE') if e['phase'] == phase)[field] = value
            with self.subTest(phase=phase, field=field), self.assertRaises(ValueError):
                check_monitor(t)

    def test_migration_allows_only_one_canonical_forward_transfer(self):
        t = migration_trace()
        t.get('MONITOR-LIFECYCLE').append(copy.deepcopy(t.get('MONITOR-LIFECYCLE')[-1]))
        with self.assertRaisesRegex(ValueError, 'duplicate causal phase MIGRATION'):
            check_monitor(t)

    def test_drain_begin_may_follow_real_suspend_clear(self):
        t = monitor_trace()
        phases = {e['phase']: e for e in t.get('MONITOR-LIFECYCLE')}
        phases['CONTEXT_CLEAR'].update(tick='3', eventSeq='3')
        phases['DRAIN_BEGIN'].update(tick='4', eventSeq='4')
        check_monitor(t)

    def test_monitor_drain_requires_release_ack_before_resume(self):
        t = monitor_trace()
        check_monitor(t)
        t.get('MONITOR-LIFECYCLE')[5]['tick'] = '10'
        with self.assertRaisesRegex(ValueError, 'drain/resume'):
            check_monitor(t)

    def test_legacy_monitor_drain_keeps_full_cpu_lifecycle(self):
        t = monitor_trace()
        t.config['monitor'] = 'legacy'
        t.records['MONITOR-LIFECYCLE'] = [e for e in t.get('MONITOR-LIFECYCLE') if e['phase'] not in ('RELEASE_SEND', 'RELEASE_ACK')]
        check_monitor(t)
        next(e for e in t.get('MONITOR-LIFECYCLE') if e['phase'] == 'DRAIN_END')['tick'] = '10'
        with self.assertRaisesRegex(ValueError, 'legacy drain/resume'):
            check_monitor(t)

    def test_monitor_missing_release_generation_or_fresh_pair_is_negative(self):
        for phase in ('RELEASE_ACK', 'CONTEXT_CLEAR', 'LL_RETURN', 'FRESH_SC_RETURN'):
            t = monitor_trace()
            t.records['MONITOR-LIFECYCLE'] = [e for e in t.get('MONITOR-LIFECYCLE') if e['phase'] != phase]
            with self.subTest(phase=phase), self.assertRaises(ValueError):
                check_monitor(t)
        t = monitor_trace()
        t.get('MONITOR-LIFECYCLE')[-1]['token'] = '999'
        with self.assertRaisesRegex(ValueError, 'fresh reservation'):
            check_monitor(t)

    def test_fence_actual_cut_and_child_closure(self):
        t = fence_trace()
        check_fence_history(t)
        t.get('ORDER-OBLIGATION')[1]['tick'] = '11'
        with self.assertRaisesRegex(ValueError, 'before child'):
            check_fence_history(t)

    def test_fence_snapshot_cannot_omit_cut_or_children_or_extend_to_postcut(self):
        for change in ('accesses', 'childId', 'proof'):
            t = fence_trace()
            if change == 'accesses':
                t.get('ORDER-FENCE')[1]['accesses'] = '1:0:0:1:1'
            elif change == 'childId':
                t.get('ORDER-OBLIGATION')[1]['childId'] = 'missing'
            else:
                t.get('ORDER-OBLIGATION')[1]['proof'] = 'SendSucceeded'
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_fence_history(t)

    def test_scope_snapshot_does_not_widen_split_ish(self):
        t = fence_trace(scope=True)
        check_fence_history(t, scope=True)
        t.get('ORDER-SCOPE')[0]['coveredNodes'] = '0,1'
        with self.assertRaisesRegex(ValueError, 'domain snapshot'):
            check_fence_history(t, scope=True)

    def test_wide_ish_scope_explicitly_covers_both_nodes(self):
        t = fence_trace(scope=True)
        t.config.update(domain='wide-ISH', variant='wide-ISH')
        t.get('ORDER-SCOPE')[0]['coveredNodes'] = '0,1'
        check_fence_history(t, scope=True)
        t.get('ORDER-SCOPE')[0]['coveredNodes'] = '0'
        with self.assertRaisesRegex(ValueError, 'domain snapshot'):
            check_fence_history(t, scope=True)

    def test_scope_unrelated_traffic_and_postcut_are_not_waited_on(self):
        for field, value in [('postCutWaited', '1'), ('collectiveParticipants', '2'), ('unrelatedProgress', '0')]:
            t = fence_trace(scope=True)
            t.get('ORDER-SCOPE')[0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                check_fence_history(t, scope=True)

    def test_scope_reference_node_socket_mapping_is_explicit(self):
        for tc in (256, 257, 258, 259):
            for variant in ('dmb-ish', 'dsb-ish'):
                focus = tuple(TABLE['programs'][str(tc)]['focus'])
                self.assertIn(focus, allowed_outcomes(tc, variant, 'split-ISH', [0, 1]))
                self.assertNotIn(focus, allowed_outcomes(tc, variant, 'split-ISH', [0, 0]))
                self.assertNotIn(focus, allowed_outcomes(tc, variant, 'wide-ISH', [0, 1]))
                self.assertIn(focus, allowed_outcomes(tc, variant, 'split-ISH', [0, 0], [0, 1]))

    def test_ish_single_socket_cut_keeps_two_local_store_lines(self):
        t = fence_trace()
        t.config['variant'] = 'dsb-ish'
        for e in t.get('ORDER-ACCESS'):
            e.update(home='0', targetNode='0')
        for e in t.get('ORDER-FENCE'):
            e.update(domain='ish', targets='0')
        check_fence_history(t)
        t.get('ORDER-FENCE')[1]['targets'] = '0,1'
        with self.assertRaisesRegex(ValueError, 'actual Homes'):
            check_fence_history(t)

    def test_duplicate_monitor_release_ack_is_idempotent(self):
        t = monitor_trace()
        t.get('MONITOR-LIFECYCLE').append(event('ACK_REPLAY', 12, pending_release=0, installed=0))
        check_monitor(t)
        t.get('MONITOR-LIFECYCLE')[-1]['installed'] = '1'
        with self.assertRaisesRegex(ValueError, 'revived obligation'):
            check_monitor(t)

    def test_duplicate_fence_response_must_not_retire_twice(self):
        t = fence_trace()
        response = dict(t.get('ORDER-FENCE')[2], phase='RESPONSE_REPLAY', tick='11')
        t.get('ORDER-FENCE').append(response)
        check_fence_history(t)
        response['retireCount'] = '2'
        with self.assertRaisesRegex(ValueError, 'extra retirement'):
            check_fence_history(t)

    def test_store_observation_reversal_is_not_hidden_by_final_value(self):
        t = EvidenceTrace(261, 'store-order', rounds=2)
        for seq in range(1, 5):
            for phase, tick in [('ARCH', 0), ('ENQUEUE', 1), ('APPLY', 2)]:
                t.records['ORDER-STORE'].append(event(phase, seq * 4 + tick,
                    orderSeq=seq, value=(seq + 1) // 2, round=(seq - 1) // 2))
        t.records['ORDER-OBSERVE'] = [dict(node='1', thread='0', sample=str(i), value=str(v)) for i, v in enumerate((2, 2))]
        t.records['ORDER-STORE-FINAL'] = [dict(node='1', thread='0', value='2', guard=str(0x5a5aa5a5),
                                             expectedGuard=str(0x5a5aa5a5), drained='1', errors='0')]
        t.records['ORDER-STORE-COVERAGE'] = [dict(sameValue='2', dirtyOwnerTransfer='1', neighborGuard='1')]
        check_store_history(t)
        t.get('ORDER-OBSERVE')[1]['value'] = '1'
        with self.assertRaisesRegex(ValueError, 'reversal'):
            check_store_history(t)

    def test_queue_retry_stable_identity_and_exactly_once_terminal(self):
        t = EvidenceTrace(262, 'ack-loss', ('capacity-1', 'capacity-2', 'capacity-default'))
        for stage, capacity in zip(t.stages(), (1, 2, 2)):
            t.records['ORDER-QUEUE'].append(dict(phase='SUMMARY', stage=stage, capacity=str(capacity),
                maxDepth=str(capacity), rejected='1', retried='1', independentProgress='1',
                ackLost='1', ackDuplicated='1', lateClearTicks='200', oldTombstoneTicks='100'))
            for identity in (1, 2):
                timing = ((identity * 4, identity * 4 + 1, identity * 4 + 2, identity * 4 + 3)
                          if capacity == 1 else (identity, identity + 2, identity + 4, identity + 6))
                for phase, tick in zip(('ADMIT', 'DATA', 'APPLY', 'COMPLETE'), timing):
                    t.records['ORDER-QUEUE'].append(event(phase, tick, stage=stage,
                        commitId=identity, orderSeq=identity, depth=1 if capacity == 1 else identity))
            for phase in ('REJECT', 'RETRY', 'ACK_DROP', 'ACK_DUPLICATE', 'LATE_CLEAR'):
                t.records['ORDER-QUEUE'].append(event(phase, 10, stage=stage, commitId=1, orderSeq=1,
                                                     delayTicks=200))
        check_queue(t)
        t.get('ORDER-QUEUE').append(copy.deepcopy(t.get('ORDER-QUEUE')[4]))
        with self.assertRaisesRegex(ValueError, 'duplicate causal phase COMPLETE'):
            check_queue(t)

    def test_relay_requires_all_stages_and_actual_reads_from(self):
        t = EvidenceTrace(263, 'acquire-rmw-relay', ('lse', 'llsc'))
        names = ('WRITE_X', 'RELEASE_Y', 'ACQUIRE_Y', 'RELEASE_Z', 'ACQUIRE_Z', 'READ_X')
        for stage in t.stages():
            t.records['ORDER-RELAY'].append(dict(iteration='0', stage=stage, flag='1', value='1', errors='0'))
            for i, phase in enumerate(names):
                node, cpu = ((0, 0), (0, 0), (1, 0), (1, 0), (0, 1), (0, 1))[i]
                t.records['ORDER-RELAY'].append(event(phase, i + 1, node=node, cpu=cpu,
                    stage=stage, iteration=0, readsFrom='y' if i == 2 else 'z',
                    storeId='y' if i == 1 else 'z', accessId='a', parentAcquire='a',
                    value=1, entry=stage, acquire=1, release=1, success=1))
        check_relay(t)
        t.get('ORDER-RELAY')[-3]['parentAcquire'] = 'unrelated'
        with self.assertRaisesRegex(ValueError, 'lost acquired predecessor'):
            check_relay(t)
        t.get('ORDER-RELAY')[-3]['parentAcquire'] = 'a'
        t.records['ORDER-RELAY'] = [e for e in t.get('ORDER-RELAY') if e['stage'] != 'llsc']
        with self.assertRaisesRegex(ValueError, 'missing/extra cumulative'):
            check_relay(t)


if __name__ == '__main__':
    unittest.main()
