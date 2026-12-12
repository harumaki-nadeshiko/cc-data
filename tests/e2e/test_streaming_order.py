"""Docker-only full/native equivalence, archive integrity and bounded RSS."""
import copy
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import memory_order_verify as full
from test_memory_order_verify import fence_trace, record
from zstd_archive import transform


def native(trace, output, max_rss_mib=128, extra=()):
    source = output / 'input.log'
    rows = [(tag, e) for tag, events in trace.records.items() for e in events]
    rows.sort(key=lambda x: (full.position(x[1]), x[0]))
    source.write_text(''.join(record(tag, **e) + '\n' for tag, e in rows))
    args = [str(ROOT / 'build/streaming_order_checker'), '--tc', str(trace.tc),
            '--scratch', str(output), '--metadata', str(output / 'metadata.log'),
            '--result', str(output / 'native.json'), '--max-rss-mib', str(max_rss_mib),
            '--nodes', str(trace.nodes), '--sockets', str(trace.sockets),
            '--threads', trace.config.get('threads', '1'), '--rounds', str(trace.rounds),
            '--domain', trace.config['domain'], '--variant', trace.config['variant'],
            '--file', str(source), '-', '0'] + list(extra)
    proc = subprocess.run(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if not (output / 'native.json').exists():
        raise AssertionError(proc.stdout)
    return json.loads((output / 'native.json').read_text())


class StreamingTests(unittest.TestCase):
    def test_public_verify_cli_stream_and_reference_match(self):
        from test_memory_order_verify import fixture
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            tmp = Path(tmp)
            trace = fence_trace(False)
            native(trace, tmp)
            _, base = fixture(260, 'dsb-osh')
            base = [s.replace('completed=1 ', 'completed=4 ') for s in base]
            base += [record('ORDER_ROUND_DONE', round=0, stage=s, errors=0) for s in trace.stages()]
            meta = tmp / 'simout.log'
            meta.write_text('\n'.join(base) + '\n')
            import gzip
            compressed = tmp / 'input.log.oev.gz'
            with gzip.open(compressed, 'wb') as stream:
                stream.write((tmp / 'input.log').read_bytes())
            for reference, evidence in ((False, tmp / 'input.log'),
                                        (True, tmp / 'input.log'),
                                        (False, compressed)):
                command = [sys.executable, str(ROOT / 'tests/e2e/verify.py'), '--tc', '260',
                           '--max-rss-mib', '128', '--simout', str(meta),
                            '--fault-log', str(evidence)]
                if reference:
                    command.append('--full-history')
                else:
                    command += ['--stream-output', str(tmp / 'stream-out')]
                env = dict(os.environ, EP_CHECKER_SCRATCH_ROOT=str(tmp), TMPDIR=str(tmp))
                proc = subprocess.run(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                self.assertEqual(proc.returncode, 0, proc.stdout)
                self.assertIn('>>> TC260 PASSED <<<', proc.stdout)

    def test_existing_fence_contract_cases_match_full(self):
        import test_memory_order_verify as fixtures
        cases = (
            'test_duplicate_fence_response_must_not_retire_twice',
            'test_fence_actual_cut_and_child_closure',
            'test_fence_snapshot_cannot_omit_cut_or_children_or_extend_to_postcut',
            'test_ish_single_socket_cut_keeps_two_local_store_lines',
            'test_scope_snapshot_does_not_widen_split_ish',
            'test_scope_unrelated_traffic_and_postcut_are_not_waited_on',
            'test_wide_ish_scope_explicitly_covers_both_nodes',
        )
        original = full.check_fence_history
        def compared(trace, scope=False):
            try:
                original(trace, scope)
                expected = 'PASS'
            except (KeyError, ValueError):
                expected = 'FAIL'
            with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
                stats = native(trace, Path(tmp))
            self.assertEqual(stats['verdict'], expected, stats)
            return original(trace, scope)
        with mock.patch.object(fixtures, 'check_fence_history', compared):
            for name in cases:
                with self.subTest(case=name):
                    getattr(fixtures.CausalEvidenceTests(), name)()

    def test_many_concurrent_fences_spill_before_missing_return(self):
        trace = fence_trace(True)
        for i in range(1000):
            trace.records['ORDER-FENCE'].append(dict(trace.records['ORDER-FENCE'][0],
                fenceId=str(i + 100), tick='500', eventSeq=str(i)))
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            stats = native(trace, Path(tmp), max_rss_mib=96)
        self.assertEqual(stats['verdict'], 'FAIL', stats)
        self.assertIn('missing SNAPSHOT at EOF', stats['message'])
        self.assertLess(stats['vm_hwm_kib'], 96 * 1024)

    def test_public_frontend_preserves_metadata_and_exit_checks(self):
        from test_memory_order_verify import fixture
        from check_streaming_order import check
        for bad in (False, True):
            trace = fence_trace(False)
            config, base = fixture(260, 'dsb-osh')
            base = [s.replace('completed=1 ', 'completed=4 ') for s in base]
            for stage in trace.stages():
                base.append(record('ORDER_ROUND_DONE', round=0, stage=stage, errors=0))
            if bad:
                base = [s.replace('pending_grants=0', 'pending_grants=1') if '[EP-STATE]' in s else s for s in base]
            with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
                tmp = Path(tmp)
                metadata = tmp / 'simout.log'
                metadata.write_text('\n'.join(base) + '\n')
                # native() creates the exact sorted fence input as well.
                native(trace, tmp)
                expected = full.verify(260, base + [record(tag, **e) for tag, es in trace.records.items() for e in es])[0]
                stats = check(260, [metadata, tmp / 'input.log'], tmp / 'out', 128, config)
                self.assertEqual(stats['verdict'] == 'PASS', expected, stats)
                self.assertEqual(expected, not bad)

    def test_truncated_zstd_is_tooling_not_pass(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            tmp = Path(tmp)
            archive = io.BytesIO()
            digest, size = transform(io.BytesIO(b'unrelated\n' * 10000), archive)
            path = tmp / 'truncated.zst'
            path.write_bytes(archive.getvalue()[:-2])
            stats = native(fence_trace(True), tmp,
                           extra=['--file', str(path), digest, str(size)])
            self.assertEqual(stats['verdict'], 'ERROR(tooling)', stats)
            self.assertFalse(stats['archives_verified'])

    def test_chunked_members_exact_set_and_unordered_fallback(self):
        from fence_evidence import reassemble
        for scope in (False, True):
            for mutation in ('golden', 'reordered', 'duplicate', 'missing', 'count', 'descriptor'):
                t = fence_trace(scope)
                events = []
                for e in t.records['ORDER-FENCE']:
                    if e['phase'] != 'SNAPSHOT':
                        events.append(e)
                        continue
                    members = e['accesses'].split(',')
                    if mutation == 'reordered':
                        members.reverse()
                    if mutation == 'duplicate':
                        members[-1] = members[0]
                    chunks = [members[i:i + 2] for i in range(0, len(members), 2)]
                    for index, chunk in enumerate(chunks):
                        value = dict(e, phase='SNAPSHOT' if index == 0 else 'SNAPSHOT-ACCESS',
                                     accesses=','.join(chunk), chunkIndex=str(index),
                                     chunks=str(len(chunks)), accessCount=str(len(chunk)),
                                     totalEntries=str(len(members)), clockSource='requester-local')
                        if mutation == 'missing' and index == len(chunks) - 1:
                            continue
                        if mutation == 'count' and index == 1:
                            value['accessCount'] = '100'
                        if mutation == 'descriptor' and index == 1:
                            value['clockSource'] = 'changed'
                        events.append(value)
                t.records['ORDER-FENCE'] = events
                try:
                    full.check_fence_history(t, scope)
                    expected = 'PASS'
                except (KeyError, ValueError):
                    expected = 'FAIL'
                with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
                    actual = native(t, Path(tmp))
                self.assertEqual(actual['verdict'], expected, (scope, mutation, actual))

    def test_equivalence_golden_and_mutations(self):
        rows = []
        for scope in (False, True):
            for mutation in ('golden', 'proof', 'accesses', 'pending', 'late-child',
                             'missing-return', 'same-time', 'duplicate-child',
                             'elided', 'domain', 'cut', 'targets', 'retire'):
                t = fence_trace(scope)
                if mutation == 'proof':
                    t.records['ORDER-OBLIGATION'][1]['proof'] = 'SendOnly'
                elif mutation == 'accesses':
                    t.records['ORDER-FENCE'][1]['accesses'] = 'none'
                elif mutation == 'pending':
                    t.records['ORDER-FENCE'][2]['pending'] = '1'
                elif mutation == 'late-child':
                    t.records['ORDER-OBLIGATION'][1]['tick'] = '11'
                elif mutation == 'missing-return':
                    t.records['ORDER-FENCE'] = [e for e in t.records['ORDER-FENCE'] if e['phase'] != 'RETURN']
                elif mutation == 'same-time':
                    t.records['ORDER-FENCE'][2].update(tick='4', eventSeq='4')
                elif mutation == 'duplicate-child':
                    t.records['ORDER-OBLIGATION'].append(copy.deepcopy(t.records['ORDER-OBLIGATION'][1]))
                elif mutation == 'elided':
                    t.records['ORDER-FENCE'][1].update(targets='none', elided='0,1')
                elif mutation == 'domain':
                    t.records['ORDER-FENCE'][1]['domain'] = 'bad'
                elif mutation == 'cut':
                    t.records['ORDER-FENCE'][1]['cutSeq'] = '0'
                elif mutation == 'targets':
                    t.records['ORDER-FENCE'][1]['targets'] = '99'
                elif mutation == 'retire':
                    t.records['ORDER-FENCE'][3]['tick'] = '1'
                try:
                    full.check_fence_history(t, scope)
                    expected = 'PASS'
                except (KeyError, ValueError):
                    expected = 'FAIL'
                with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
                    actual = native(t, Path(tmp))
                self.assertEqual(actual['verdict'], expected, (scope, mutation, actual))
                rows.append(dict(scope=scope, mutation=mutation, full=expected, streaming=actual['verdict']))
        print('EQUIVALENCE ' + json.dumps(rows), flush=True)

    def test_large_compressed_input_with_explicit_rss_cap(self):
        # >1 GiB decoded input in one child; live set is independent of total
        # evidence. The child is explicitly spawned with a 96 MiB cap.
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            tmp = Path(tmp)
            t = fence_trace(True)
            source = tmp / 'large.zst'
            class Synthetic:
                def __init__(self):
                    self.i = 0
                def read(self, size):
                    if self.i == 10000:
                        return b''
                    self.i += 1
                    return (b'[UNRELATED] padding=' + b'x' * 1024 + b'\n') * 128
            with source.open('wb') as out:
                digest, size = transform(Synthetic(), out)
            stats = native(t, tmp, max_rss_mib=96,
                           extra=['--file', str(source), digest, str(size)])
            self.assertEqual(stats['verdict'], 'PASS', stats)
            self.assertGreater(stats['decoded_bytes'], 1024**3)
            self.assertLess(stats['vm_hwm_kib'], 96 * 1024)
            print('BOUNDED_RSS ' + json.dumps(stats), flush=True)

    def test_large_authoritative_active_window_spills_and_continues(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as tmp:
            tmp = Path(tmp)
            trace = fence_trace(True)
            # These generations are not cut-selected, exactly as permitted by
            # the full checker. They still exercise alias/access/child state,
            # backwards-edge detection, and real disk spill under the cap.
            source = tmp / 'active.log'
            with source.open('w') as out:
                for i in range(150000):
                    base = dict(session='9', node='0', cpu='0', contextGeneration=str(i // 100),
                                orderSeq=str(i % 100), childId='1', kind='load', tick=str(i + 1000),
                                eventSeq='1', home='0', targetNode='0', line='4096', children='1')
                    out.write(record('ORDER-OBLIGATION', **dict(base, phase='REGISTER')) + '\n')
                    out.write(record('ORDER-ACCESS', **dict(base, phase='ARCH', eventSeq='2')) + '\n')
                    out.write(record('ORDER-OBLIGATION', **dict(base, phase='COMPLETE', eventSeq='3', proof='LoadComplete')) + '\n')
            stats = native(trace, tmp, max_rss_mib=96,
                           extra=['--file', str(source), '-', '0'])
            self.assertEqual(stats['verdict'], 'PASS', stats)
            self.assertGreater(stats['spill_writes'], 150000)
            self.assertLess(stats['vm_hwm_kib'], 96 * 1024)
            print('ACTIVE_WINDOW_RSS ' + json.dumps(stats), flush=True)


if __name__ == '__main__':
    assert Path('/.dockerenv').exists(), 'Docker required'
    unittest.main()
