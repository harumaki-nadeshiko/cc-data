"""Old/v2 verdict equivalence, fail-closed identity, disk/drain/archive gates."""
import copy
import io
import json
import re
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
from order_evidence import Decoder, expanded_lines
from memory_order_verify import Trace, fields, check_fence_history
from protocol_watchdog import Progress
from test_memory_order_verify import fence_trace, fixture, record
from verify import selected_lines
from archive_run_logs import archive_run
from zstd_archive import transform
from run_phase1_wrapup_matrix import DiskAdmission, StageBudget


def compact(records):
    aliases, result = {}, []
    for tag, event in records:
        e = dict(event)
        if tag in ('ORDER-ACCESS', 'ORDER-OBLIGATION', 'OUTER-ORDER'):
            stream = tuple(e[k] for k in ('session', 'node', 'cpu', 'contextGeneration'))
            if stream not in aliases:
                aliases[stream] = e['node'] + ':' + str(len(aliases) + 1)
                result.append(record('ORDER-STREAM', sid=aliases[stream], **dict(zip(
                    ('session', 'node', 'cpu', 'contextGeneration'), stream))))
            for k in ('session', 'node', 'cpu', 'contextGeneration'):
                e.pop(k, None)
            e['sid'] = aliases[stream]
        result.append(record(tag, **e))
    return result


class CompactTests(unittest.TestCase):
    def test_frozen_contract_golden_record_by_record_and_all_conclusions(self):
        import re
        import memory_order_verify as verifier
        import patch_combo_audit as audit
        from test_memory_order_verify import litmus_fixture
        contract = json.loads(Path(__file__).with_name('consumer_evidence_contract.json').read_text())
        self.assertEqual(contract['dictionary_fields'], ['session', 'node', 'cpu', 'contextGeneration'])
        golden = fence_trace()
        rows = [(tag, e) for tag in golden.records for e in golden.records[tag]]
        # Pass-through events are protected too, including optional fields.
        rows += [(tag, dict(phase='ARCH' if tag == 'ORDER-STORE' else 'ADMIT',
                  session='1', node='0', cpu='0', contextGeneration='1', orderSeq='1',
                  line='4096', value='1', round='0', stage='main', sameValue='1',
                  tick='1', eventSeq='1', optionalConsumerField='retained'))
                 for tag in ('ORDER-STORE', 'ORDER-QUEUE', 'ORDER-RELAY')]
        old = [record(tag, **e) for tag, e in rows]
        new = compact(rows)
        def parsed(lines):
            return [(re.findall(r'\[([A-Z0-9_-]+)\]', line)[-1], fields(line))
                    for line in expanded_lines(lines) if '[ORDER-STREAM]' not in line]
        self.assertEqual(parsed(old), parsed(new))
        for tc in (260, 261, 262, 263, 264):
            self.assertEqual(parsed(selected_lines(old, tc)), parsed(selected_lines(new, tc)))
        # Every callable strict fence gate sees the same full event dictionaries.
        for scope in (False, True):
            original = fence_trace(scope)
            records = [(tag, e) for tag in original.records for e in original.records[tag]]
            decoded = copy.deepcopy(original); decoded.records.clear()
            for tag, e in parsed(compact(records)): decoded.records[tag].append(e)
            self.assertEqual(dict(original.records), dict(decoded.records))
            for bad in (False, True):
                if bad:
                    original.get('ORDER-OBLIGATION')[1]['proof'] = 'SendOnly'
                    decoded.get('ORDER-OBLIGATION')[1]['proof'] = 'SendOnly'
                def conclusion(t):
                    try: verifier.check_fence_history(t, scope=scope); return 'PASS'
                    except ValueError as error: return str(error)
                self.assertEqual(conclusion(original), conclusion(decoded))
        # Public checker conclusions (positive and fail-closed negative) match.
        for tc, outcome in ((256, (0, 0)), (257, (1, 1)), (259, (0, 0, 0, 0))):
            _, base = litmus_fixture(tc, outcome)
            for tail in ([], [record('ORDER-INJECT', phase='EXPIRED', round=0)]):
                self.assertEqual(verifier.verify(tc, base + old + tail, require_model=False),
                                 verifier.verify(tc, base + new + tail, require_model=False))
        a, b = Progress(0), Progress(0)
        for line in old: a.consume('golden', line, 1)
        for line in new: b.consume('golden', line, 1)
        for field in ('failure', 'pending', 'transactions', 'cuts', 'business', 'completed'):
            self.assertEqual(getattr(a, field), getattr(b, field), field)
        for tag, _ in rows:
            self.assertTrue(audit.EVIDENCE.search('[' + tag + ']'), tag)

    def test_order_store_producer_is_unfiltered_and_complete(self):
        root = Path(__file__).resolve().parents[2]
        cc = (root / 'gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc').read_text()
        seq = (root / 'gem5/src/mem/ruby/system/Sequencer.cc').read_text()
        start = cc.index('EPBackend::traceArchitectureStore')
        body = cc[start:cc.index('\n}\n', start)]
        self.assertIn('inform("[ORDER-STORE]', body)
        self.assertNotIn('orderEvidence(', body)
        for field in ('session', 'node', 'cpu', 'contextGeneration', 'orderSeq', 'phase',
                      'line', 'value', 'round', 'sameValue', 'eventSeq', 'tick'):
            self.assertIn(field + '=', body, field)
        for phase in ('"ARCH"', '"ENQUEUE"'):
            self.assertIn('traceArchitectureStore(' + phase, seq)
        self.assertEqual(seq.count('traceArchitectureStore("ARCH"'), 1)
        self.assertEqual(seq.count('traceArchitectureStore("ENQUEUE"'), 1)

    def test_frozen_model_receipt_sidecars_are_portable_and_hash_clean(self):
        import memory_order_verify as verifier
        root = Path(__file__).resolve().parents[2]
        receipt = root / 'build/m1/litmus/model-verification.json'
        if not receipt.exists():
            self.skipTest('frozen model receipt is not present in this checkout')
        self.assertEqual(verifier.model_errors(str(receipt)), [])
        data = json.loads(receipt.read_text())
        for name, entry in data['programs'].items():
            invocation = json.loads((receipt.parent / entry['command']['path']).read_text())
            self.assertEqual((invocation['schema'], invocation['format'], invocation['cwd']),
                             (2, 'relative-v1', 'herd/libdir'), name)
            self.assertEqual(invocation['argv'][0], 'herd/bin/herd7')
            self.assertEqual(invocation['argv'][15], 'programs/' + name)
            self.assertFalse(any(str(value).startswith('/') for value in invocation['argv']), name)

    def test_contract_events_are_kept_by_every_consumer_filter(self):
        contract = json.loads(Path(__file__).with_name('consumer_evidence_contract.json').read_text())
        for tag in ('ORDER-STORE', 'ORDER-QUEUE', 'ORDER-RELAY', 'ORDER-STORE-FINAL',
                    'ORDER-STORE-COVERAGE', 'ORDER-OBSERVE'):
            self.assertIn(tag, contract['required_fields'])
            self.assertTrue(any(re.match(pattern, tag)
                                for pattern in contract['protected_tag_patterns']), tag)
        fields = dict(session='1', node='0', cpu='0', contextGeneration='1', orderSeq='1',
                      phase='ARCH', line='4096', value='1', round='0', sameValue='1',
                      tick='1', eventSeq='1')
        for tc, tag in ((261, 'ORDER-STORE'), (262, 'ORDER-QUEUE'), (263, 'ORDER-RELAY'),
                        (260, 'ORDER-FENCE'), (264, 'ORDER-SCOPE')):
            line = record(tag, **dict(fields, stage='main', socket='0', commitId='1',
                                      depth='1', iteration='0', fenceId='1', cutSeq='1',
                                      kind='dmb', domain='sy', accessClass='all'))
            kept = [re.findall(r'\[([A-Z0-9_-]+)\]', text)[-1]
                    for text in selected_lines([line], tc)]
            self.assertIn(tag, kept, (tc, tag))

    def test_producer_keeps_prearm_same_generation_causal_closure(self):
        root = Path(__file__).resolve().parents[2]
        hh = (root / 'gem5/src/mem/ruby/protocol/chi/ep/EPBackend.hh').read_text()
        cc = (root / 'gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc').read_text()
        self.assertIn('writeOrderEvidence(_evidencePrelude[s]);', hh)
        self.assertIn('_evidencePrelude.erase(s);', cc)
        self.assertIn('if (!_evidenceActive.count(f.stream)) break;', cc)

    def test_old_new_fields_and_exact_fence_verdict_equivalent(self):
        for scope in (False, True):
            original = fence_trace(scope)
            check_fence_history(original, scope=scope)
            tuples = [(tag, e) for tag in original.records for e in original.records[tag]]
            new = compact(tuples)
            decoded = copy.deepcopy(original)
            decoded.records.clear()
            for line in expanded_lines(new):
                tag = line.split(']', 1)[0][1:]
                if tag != 'ORDER-STREAM': decoded.records[tag].append(fields(line))
            check_fence_history(decoded, scope=scope)
            required = ('session', 'node', 'cpu', 'contextGeneration', 'orderSeq',
                        'kind', 'home', 'targetNode', 'line', 'acquire', 'children', 'tick', 'eventSeq')
            for a, b in zip(original.get('ORDER-ACCESS'), decoded.get('ORDER-ACCESS')):
                self.assertEqual({k: a[k] for k in required}, {k: b[k] for k in required})
            for trace in (original, decoded):
                trace.get('ORDER-OBLIGATION')[1]['proof'] = 'SendOnly'
                with self.assertRaisesRegex(ValueError, 'completion proof'):
                    check_fence_history(trace, scope=scope)

    def test_disk_trace_expands_dictionary(self):
        config, base = fixture(260, 'dsb-osh')
        t = fence_trace()
        records = [(tag, e) for tag in t.records for e in t.records[tag]]
        old = Trace(260, base + [record(tag, **e) for tag, e in records])
        new = Trace(260, selected_lines(base + compact(records), 260))
        try:
            check_fence_history(old)
            check_fence_history(new)
            self.assertEqual(len(old.get('ORDER-ACCESS')), len(new.get('ORDER-ACCESS')))
        finally:
            old.close(); new.close()

    def test_unknown_rebound_and_conflicting_alias_fail_closed(self):
        d = Decoder()
        self.assertEqual(d.expand('[UBIO-IPC]', dict(nid='1', sid='0')), dict(nid='1', sid='0'))
        with self.assertRaisesRegex(ValueError, 'undefined'):
            d.expand('[ORDER-ACCESS]', dict(sid='0:1'))
        d.expand('[ORDER-STREAM]', dict(sid='0:1', session='4', node='0', cpu='1', contextGeneration='8'))
        with self.assertRaisesRegex(ValueError, 'rebound'):
            d.expand('[ORDER-STREAM]', dict(sid='0:1', session='5', node='0', cpu='1', contextGeneration='8'))
        with self.assertRaisesRegex(ValueError, 'conflicting'):
            d.expand('[ORDER-ACCESS]', dict(sid='0:1', session='5'))

    def test_watchdog_old_compact_pending_and_terminal_equal(self):
        old, new = Progress(0), Progress(0)
        rows = []
        for index, event in enumerate(('accept', 'cpu_return')):
            e = dict(session='3', node='0', cpu='1', contextGeneration='2', orderSeq='7',
                     generation='2', seq='7', tick=str(index + 1), eventSeq=str(index + 1), event=event)
            rows.append(('OUTER-ORDER', e))
            old.consume('ep', record('OUTER-ORDER', **e), 1)
        for line in compact(rows): new.consume('ep', line, 1)
        self.assertEqual(old.pending, new.pending)
        self.assertIsNone(new.failure)

    def test_no_old_byte_quota_and_disk_reserve_is_resource(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with (root / 'large.oev.gz').open('wb') as stream: stream.truncate(600 * 2**20)
            DiskAdmission(root, reserve=0).check(root)
            with self.assertRaisesRegex(RuntimeError, 'ERROR_RESOURCE_DISK'):
                DiskAdmission(root, reserve=2**80).check(root)

    def test_adaptive_budget_tracks_real_retirements_not_ticks(self):
        item = dict(topo='2n1s', timeout_sec=10, simulation_timeout_sec=10,
                    observation_timeout_sec=600, observation_max_sec=1200)
        clock = StageBudget(0, item)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for node in range(2):
                (root / ('observation-node%d.json' % node)).write_text(json.dumps(dict(
                    node=node, guest_done=5, monotonic=105, initial_pending=100,
                    pending=99, retired=1)))
            clock.observe_drain(root)
            self.assertEqual(clock.phase, 'observation')
            self.assertEqual(clock.observation_budget, 1200)
            self.assertFalse(clock.snapshot(106)['progressing_at_deadline'])
            e = dict(node=0, guest_done=5, monotonic=110, initial_pending=100, pending=98, retired=2)
            (root / 'observation-node0.json').write_text(json.dumps(e))
            clock.observe_drain(root)
            self.assertTrue(clock.snapshot(111)['progressing_at_deadline'])

    def test_zstd_roundtrip_incomplete_and_archive_preserves_verdict(self):
        raw = b'evidence' * 200000
        archive = io.BytesIO()
        digest, size = transform(io.BytesIO(raw), archive)
        self.assertEqual(transform(io.BytesIO(archive.getvalue()), None, True), (digest, size))
        with self.assertRaises(RuntimeError): transform(io.BytesIO(archive.getvalue()[:-2]), None, True)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'runner.log').write_bytes(raw)
            (root / 'verify_tc260.log').write_text('verdict')
            (root / 'result.json').write_text('{"status":"FAIL"}')
            row = dict(log_base=str(root), guest_output=str(root / 'guest'))
            archive_run(row)
            self.assertFalse((root / 'runner.log').exists())
            self.assertTrue((root / 'runner.log.zst').exists())
            self.assertEqual((root / 'verify_tc260.log').read_text(), 'verdict')
            self.assertEqual(json.loads((root / 'result.json').read_text())['status'], 'FAIL')

    def test_archive_integrity_failure_keeps_original(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            path = root / 'runner.log'; path.write_bytes(b'a' * 4096)
            with mock.patch('archive_run_logs.transform', side_effect=[('a', 4096), ('b', 4096)]):
                with self.assertRaisesRegex(RuntimeError, 'integrity'):
                    archive_run(dict(log_base=str(root), guest_output=str(root / 'guest')))
            self.assertTrue(path.exists())

    def test_strict_pass_keeps_only_summary_verdict_and_nonpass_archives_oev(self):
        import gzip
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            guest = root.parent / (root.name + '-guest')
            guest.mkdir()
            (guest / 'simout_n0').write_text('raw guest')
            (root / 'raw.oev.gz').write_bytes(gzip.compress(b'raw evidence\n' * 10000))
            (root / 'runner.log').write_text('raw log')
            (root / 'verify_tc262.log').write_text('>>> TC262 PASSED <<<')
            row = dict(log_base=str(root), guest_output=str(guest), status='PASS',
                       verified=True, verify_executed=True, exit_code=0)
            archive_run(row)
            self.assertEqual({p.name for p in root.iterdir()}, {'summary.json', 'verdict.json'})
            self.assertFalse(guest.exists())
            self.assertIn('PASSED', json.loads((root/'verdict.json').read_text())['verdict_evidence']['verify_tc262.log'])
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'raw.oev.gz').write_bytes(gzip.compress(b'evidence\n'*100000, compresslevel=1))
            row = dict(log_base=str(root), guest_output=str(root/'guest'), status='FAIL')
            archive_run(row)
            self.assertFalse((root/'raw.oev.gz').exists())
            self.assertTrue(row['archives'][0]['lossless_verified'])
            self.assertTrue(Path(row['archives'][0]['archive_path']).exists())
