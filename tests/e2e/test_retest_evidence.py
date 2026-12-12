"""Retest reader/chunk/queue/relay regressions; execute inside Docker only."""
import copy
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import bounded_logs
from fence_evidence import reassemble
from memory_order_verify import check_fence_history, check_queue, check_relay
from protocol_watchdog import LogReader, Progress
from test_memory_order_verify import EvidenceTrace, event, fence_trace, record
from verify import selected_lines


class RetestEvidenceTests(unittest.TestCase):
    def test_real_long_record_and_oversize_record_are_not_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'log'
            raw = b'x' * 73523
            path.write_bytes(raw + b'\nend\n')
            lines = list(bounded_logs.lines(path))
            self.assertEqual(lines[0], raw.decode())
            self.assertFalse(lines[0].truncated)
            short = list(bounded_logs.lines(path, limit=8192))[0]
            self.assertTrue(short.truncated)
            self.assertLess(len(short), 4500)
            self.assertEqual(short.byte_length, len(raw))
            self.assertEqual(short.sha256, hashlib.sha256(raw).hexdigest())
            self.assertEqual(b''.join(p for p, end, offset, number in bounded_logs.pieces(path)
                                      if number == 1), raw)
            progress = Progress(0)
            reader = LogReader(lambda: [path], progress)
            reader.drain()
            self.assertIsNone(progress.failure)
            progress.consume('oversize', short, 1)
            self.assertIsNone(progress.failure)

    def test_accumulator_bounds_unterminated_record_across_scans(self):
        accumulator = bounded_logs.Accumulator(8192)
        for _ in range(100):
            self.assertEqual(list(accumulator.feed(b'x' * 65536)), [])
            self.assertLessEqual(len(accumulator.data), 8192)
        records = list(accumulator.feed(b'\nnext\n'))
        self.assertTrue(records[0].truncated)
        self.assertEqual(records[0].byte_length, 100 * 65536)
        self.assertEqual(records[1], 'next')

    def chunk(self, trace):
        events = []
        for e in trace.get('ORDER-FENCE'):
            if e['phase'] != 'SNAPSHOT':
                events.append(e)
                continue
            values = e['accesses'].split(',')
            for index, value in enumerate(values):
                events.append(dict(e, phase='SNAPSHOT' if index == 0 else 'SNAPSHOT-ACCESS',
                    accesses=value, chunks=str(len(values)), chunkIndex=str(index),
                    totalEntries=str(len(values)), accessCount='1', clockSource='requester-local'))
        trace.records['ORDER-FENCE'] = events
        return trace

    def test_chunk_reassembly_preserves_exact_cut_and_watchdog_progress(self):
        trace = self.chunk(fence_trace())
        check_fence_history(trace)
        p = Progress(0)
        for e in trace.get('ORDER-FENCE'):
            p.consume('ep', record('ORDER-FENCE', **e), 1)
        self.assertIsNone(p.failure)
        self.assertFalse(p.fence_snapshots.pending)
        self.assertEqual(p.business, 4)
        self.assertEqual(len([e for e in reassemble(trace.get('ORDER-FENCE'))
                              if e['phase'] == 'SNAPSHOT']), 4)

    def test_missing_duplicate_or_changed_continuations_fail_closed(self):
        for change in ('missing', 'duplicate', 'cut', 'member', 'clock'):
            trace = self.chunk(fence_trace())
            events = trace.get('ORDER-FENCE')
            index = next(i for i, e in enumerate(events) if e['phase'] == 'SNAPSHOT-ACCESS')
            if change == 'missing':
                events.pop(index)
            elif change == 'duplicate':
                events.insert(index, copy.deepcopy(events[index]))
            else:
                events[index][{'cut': 'cutSeq', 'member': 'accesses', 'clock': 'clockAligned'}[change]] = '999'
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_fence_history(trace)

    def test_independent_progress_is_terminal_counter_not_constant(self):
        source = (Path(__file__).resolve().parents[2] /
                  'gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc').read_text()
        self.assertIn('++_queueIndependentProgress;', source)
        self.assertIn('std::get<2>(q->first) == 0x281000', source)
        self.assertIn('backend->_queueIndependentProgress = 0;', source)
        self.assertIn('independentProgress=%lu', source)

    def test_zero_independent_progress_fails_queue_gate(self):
        trace = EvidenceTrace(262, 'queue-capacity', ('capacity-1',))
        trace.get('ORDER-QUEUE').append(dict(phase='SUMMARY', stage='capacity-1', capacity='1',
            maxDepth='1', rejected='1', retried='1', independentProgress='0'))
        with self.assertRaisesRegex(ValueError, 'independent progress'):
            check_queue(trace)

    def test_publication_ack_reordering_does_not_claim_data_reversal(self):
        trace = EvidenceTrace(262, 'queue-capacity', ('capacity-2',))
        trace.get('ORDER-QUEUE').append(dict(phase='SUMMARY', stage='capacity-2', capacity='2',
            maxDepth='2', rejected='1', retried='1', independentProgress='1'))
        for identity in (1, 2):
            for phase, tick in zip(('ADMIT', 'DATA', 'APPLY', 'COMPLETE'),
                    (identity, identity + 2, 7 if identity == 1 else 6, identity + 8)):
                trace.get('ORDER-QUEUE').append(event(phase, tick, stage='capacity-2',
                    commitId=identity, orderSeq=identity, depth=identity))
        for phase in ('REJECT', 'RETRY'):
            trace.get('ORDER-QUEUE').append(event(phase, 1, stage='capacity-2', commitId=1, orderSeq=1))
        check_queue(trace)
        next(e for e in trace.get('ORDER-QUEUE') if e.get('commitId') == '1' and
             e['phase'] == 'DATA')['tick'] = '5'
        with self.assertRaisesRegex(ValueError, 'cache data application'):
            check_queue(trace)

    def test_verifier_filter_keeps_every_order_state_and_cpu_manifest(self):
        records = ['debug unrelated'] + [record(tag, value='1') for tag in
            ('ORDER-FENCE', 'ORDER-RELAY', 'ORDER_ROUND_DONE', 'LITMUS-RESULT',
             'LITMUS_ITERATION_DONE', 'FENCE_RETURN', 'CPU-STATE', 'UBCC-STATE',
             'PROCESS-MANIFEST-FINAL', 'PHASE')]
        self.assertEqual(list(selected_lines(records, 263)), [r for r in records if any(
            '[' + tag + ']' in r for tag in ('ORDER-RELAY', 'ORDER_ROUND_DONE',
                                           'CPU-STATE', 'UBCC-STATE', 'PHASE'))])
        self.assertIn(records[1], list(selected_lines(records, 260)))

    def relay(self):
        trace = EvidenceTrace(263, 'acquire-rmw-relay', ('lse', 'llsc'))
        trace.config['seed'] = '0'
        trace.roles = [dict(role=str(r), node=str(n), cpu=str(c))
                       for r, (n, c) in enumerate(((0, 0), (1, 0), (0, 1)))]
        for stage in trace.stages():
            trace.get('ORDER-RELAY').append(dict(iteration='0', stage=stage, flag='1', value='1', errors='0'))
            for role in trace.roles:
                trace.get('ORDER-RELAY').append(dict(role, phase='ROLE', iteration='0', stage=stage,
                    entry=stage, xHome='0', yHome='1', xSocket='0', acquiredY='1', rmwOld='0',
                    flag='1', value='1', errors='0'))
        return trace

    def test_real_role_relay_receipts_cover_both_stages(self):
        check_relay(self.relay())
        for change in ('value', 'acquire', 'rmw', 'role', 'stage'):
            trace = self.relay()
            events = trace.get('ORDER-RELAY')
            if change == 'stage':
                trace.records['ORDER-RELAY'] = [e for e in events if e['stage'] != 'llsc']
            elif change == 'role':
                events[-1]['cpu'] = '3'
            else:
                events[-2 if change in ('acquire', 'rmw') else -1][
                    {'value': 'value', 'acquire': 'acquiredY', 'rmw': 'rmwOld'}[change]] = '9'
            with self.subTest(change=change), self.assertRaises(ValueError):
                check_relay(trace)


if __name__ == '__main__':
    unittest.main()
