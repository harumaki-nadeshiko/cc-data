"""Docker-only closed-input termination, equivalence and fixed-space tests."""
import copy
import gzip
import json
import os
from pathlib import Path
import resource
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from closed_evidence import DependencyGraph, ToolingError, disk_directory
import memory_order_verify as v
from test_memory_order_verify import fence_trace, litmus_fixture, record, EvidenceTrace


def disk_trace(golden):
    # Use the real ingestion/index path with a valid independent launch fixture.
    _, launch = litmus_fixture(256, (0, 0))
    t = v.Trace(256, iter(launch))
    t.db.execute('DELETE FROM events')
    t.tc, t.config, t.rounds = golden.tc, golden.config, golden.rounds
    t.nodes, t.sockets, t.role_pes = golden.nodes, golden.sockets, golden.role_pes
    t.roles = getattr(golden, 'roles', t.roles)
    for tag, events in golden.records.items():
        for e in events:
            aid = json.dumps(v.key(e, *v.ACCESS_ID)) if tag in ('ORDER-ACCESS', 'ORDER-OBLIGATION') else None
            stream = json.dumps(v.key(e, *v.STREAM)) if aid else None
            t.db.execute('INSERT INTO events(tag,payload,aid,stream,seq,target,node,kind) VALUES(?,?,?,?,?,?,?,?)',
                (tag, json.dumps(e), aid, stream, int(e.get('orderSeq', 0)), e.get('targetNode'), e.get('node'), e.get('kind')))
    return t


class ClosedTests(unittest.TestCase):
    def test_csr_never_executes_sql(self):
        db = mock.Mock()
        db.execute.side_effect = AssertionError('per-edge SQL')
        db.executescript.side_effect = AssertionError('graph SQL')
        graph = DependencyGraph(db)
        a, b = graph.vertex('a', (1, 1)), graph.vertex('b', (1, 1))
        graph.edge(b, a, 'equal timestamp is not a total order')
        graph.ordered()
        graph.check()

    def test_fences_use_constant_number_of_sql_cursors(self):
        t = disk_trace(fence_trace())
        statements = []
        t.db.set_trace_callback(statements.append)
        try:
            v.check_fence_history(t)
            # No point lookup, INSERT/UPDATE or DAG/DFS SQL in fence checking.
            self.assertEqual(len(statements), 3, statements)
            self.assertTrue(all(s.startswith('SELECT ') for s in statements))
        finally:
            t.close()

    def test_tmpfs_spill_is_rejected(self):
        with self.assertRaisesRegex(ToolingError, 'tmpfs/ramfs is forbidden'):
            disk_directory('/dev/shm')

    def test_packed_events_preserve_all_fields_and_missing_values(self):
        entries = [dict(a='1', b='x'), dict(a='2', c=''), dict(b='y', extra='0x100')]
        packed = v.PackedEvents()
        for entry in entries:
            packed.append(entry)
        packed.freeze()
        self.assertEqual([dict(e) for e in packed], entries)

    def test_numeric_json_array_does_not_override_manifest_tag(self):
        _, lines = litmus_fixture(256, (0, 0))
        manifest = '[PROCESS-MANIFEST-INSTANTIATED] ' + json.dumps(dict(node=0, build_nodes=[0]))
        trace = v.Trace(256, lines + [manifest])
        try:
            self.assertIn(manifest, trace.lines)
        finally:
            trace.close()

    def test_dag_cycle_exact_path_and_acyclic(self):
        for cyclic in (False, True):
            with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ,
                    EP_CHECKER_CYCLE=str(Path(tmp) / 'cycle.jsonl')):
                db = sqlite3.connect(str(Path(tmp) / 'dag.db'))
                g = DependencyGraph(db)
                a, b, c = [g.vertex(n, (i, i)) for i, n in enumerate(('BEGIN', 'SNAPSHOT', 'RETURN'))]
                g.edge(a, b, 'BEGIN -> SNAPSHOT')
                g.edge(b, c, 'SNAPSHOT -> RETURN')
                if cyclic:
                    g.edge(c, a, 'bad dependency')
                g.ordered()
                if cyclic:
                    with self.assertRaisesRegex(ValueError, 'dependency cycle'):
                        g.check()
                    path = [json.loads(s) for s in Path(os.environ['EP_CHECKER_CYCLE']).read_text().splitlines()]
                    self.assertEqual(path[0], path[-1])
                    self.assertTrue({'BEGIN', 'SNAPSHOT', 'RETURN'} <= set(path))
                else:
                    g.check()
                db.close()

    def test_closed_missing_return_is_determinate(self):
        t = fence_trace()
        t.records['ORDER-FENCE'] = [e for e in t.get('ORDER-FENCE') if e['phase'] != 'RETURN']
        disk = disk_trace(t)
        try:
            with self.assertRaisesRegex(ValueError, 'missing RETURN at EOF'):
                v.check_fence_history(disk)
        finally:
            disk.close()

    def test_fence_full_streaming_equivalence(self):
        for scope in (False, True):
            for bad in (None, 'proof', 'accesses', 'pending'):
                t = fence_trace(scope)
                if bad == 'proof':
                    t.get('ORDER-OBLIGATION')[1]['proof'] = 'SendOnly'
                elif bad == 'accesses':
                    t.get('ORDER-FENCE')[1]['accesses'] = 'none'
                elif bad == 'pending':
                    t.get('ORDER-FENCE')[2]['pending'] = '1'
                disk = disk_trace(t)
                def conclusion(trace):
                    try:
                        v.check_fence_history(trace, scope)
                        return 'PASS'
                    except ValueError as error:
                        return str(error)
                try:
                    self.assertEqual(conclusion(t), conclusion(disk))
                finally:
                    disk.close()

    def test_tooling_oserror_not_dut_fail(self):
        with mock.patch.object(v, 'Trace', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(ToolingError, 'disk full'):
                v.verify(260, [])

    def test_store_queue_relay_streaming_full_equivalence(self):
        import test_memory_order_verify as fixtures
        for name, method in (
            ('check_store_history', 'test_store_observation_reversal_is_not_hidden_by_final_value'),
            ('check_queue', 'test_queue_retry_stable_identity_and_exactly_once_terminal'),
            ('check_relay', 'test_relay_requires_all_stages_and_actual_reads_from')):
            original = getattr(v, name)
            def audited(t):
                disk = disk_trace(t)
                outcomes = []
                try:
                    for trace in (t, disk):
                        try:
                            original(trace)
                            outcomes.append(None)
                        except (KeyError, ValueError) as error:
                            outcomes.append((type(error), str(error)))
                    self.assertEqual(outcomes[0], outcomes[1])
                    if outcomes[0]:
                        raise outcomes[0][0](outcomes[0][1])
                finally:
                    disk.close()
            with self.subTest(checker=name), mock.patch.object(fixtures, name, audited):
                getattr(fixtures.CausalEvidenceTests(), method)()

    def test_legacy_checker_budget_ignored(self):
        sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
        from run_phase1_wrapup_matrix import StageBudget
        clock = StageBudget(0, dict(timeout_sec=1, checker_timeout_sec=1, checker_tooling_stall_sec=120))
        clock.phase, clock.entered, clock.checker_progress = 'checker', 1, 1000
        self.assertEqual(clock.remaining(1001)[0], 119)
        self.assertTrue(clock.remaining(1120)[1].startswith('ERROR(tooling)'))

    def test_large_gzip_under_hard_memory_cap(self):
        # A separate child makes ru_maxrss meaningful; 500k authoritative
        # records expand to >150 MiB while the entire checker has 192 MiB AS.
        command = [sys.executable, str(Path(__file__).resolve()), '--large']
        result = subprocess.run(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        stats = json.loads(result.stdout)
        self.assertEqual(stats['records'], 500000)
        self.assertEqual(stats['packed_records'], 500000)
        self.assertEqual(stats['max_as_mib'], 192)
        self.assertLess(stats['peak_rss_kib'], 100 * 1024)
        print('BOUNDED_MEMORY ' + result.stdout.strip(), flush=True)

    def test_sqlite_sort_has_actual_work_progress(self):
        _, lines = litmus_fixture(256, (0, 0))
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ,
                EP_CHECKER_PROGRESS=str(Path(tmp) / 'progress.json')):
            trace = v.Trace(256, lines)
            trace.db.execute('''WITH RECURSIVE n(x) AS (VALUES(1) UNION ALL
                SELECT x+1 FROM n WHERE x<100000) SELECT sum(x) FROM n''').fetchone()
            self.assertGreater(trace.sql_work, 0)
            self.assertTrue(json.loads(Path(os.environ['EP_CHECKER_PROGRESS']).read_text())['phase'].startswith('sqlite-vm:'))
            trace.close()

    def test_disk_admission_retired_directory_race(self):
        from run_phase1_wrapup_matrix import DiskAdmission
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with mock.patch('os.walk', return_value=iter([(tmp, [], ['retired.db'])])):
                DiskAdmission(root, reserve=0).check(root)


def large():
    resource.setrlimit(resource.RLIMIT_AS, (192 * 2**20, 192 * 2**20))
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
    import bounded_logs
    _, base = litmus_fixture(256, (0, 0))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / 'large.oev.gz'
        with gzip.open(path, 'wt', compresslevel=1) as out:
            for line in base:
                out.write(line + '\n')
            for i in range(500000):
                out.write(record('ORDER-ACCESS', session=1, node=0, cpu=0, contextGeneration=i // 100,
                    orderSeq=i % 100, kind='store', targetNode=1, home=1, line=4096, children='1',
                    payload='x' * 160) + '\n')
        t = v.Trace(256, bounded_logs.lines(path))
        n = len(t.get('ORDER-ACCESS'))
        graph = DependencyGraph(t.db)
        previous = None
        for i in range(100000):
            vertex = graph.vertex('v' + str(i))
            if previous is not None:
                graph.edge(previous, vertex, 'finite-chain')
            previous = vertex
        graph.check()
        t.close()
        packed = v.PackedEvents()
        for i in range(500000):
            packed.append(dict(seq=str(i % 1000), generation=str(i // 1000), kind='load'))
        packed.freeze()
        assert sum(int(e['seq']) for e in packed) == 500 * sum(range(1000))
        print(json.dumps(dict(records=n, dag_vertices=100000,
            packed_records=len(packed), max_as_mib=192,
            peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)))


if __name__ == '__main__':
    if '--large' in sys.argv:
        large()
    else:
        unittest.main()
