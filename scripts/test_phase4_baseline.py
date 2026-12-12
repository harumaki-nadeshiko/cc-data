#!/usr/bin/env python3
"""Docker-only runner contract/negative tests; no simulator is launched."""
import copy
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest

import phase4_baseline as p4


class ContractTests(unittest.TestCase):
    def setUp(self):
        self.m = json.loads(p4.MANIFEST.read_text())

    def test_frozen_mapping(self):
        p4.validate_manifest(self.m)
        for n in (1, 2, 8):
            self.assertTrue(p4.pair_audit(self.m, n, Path('/out'), Path('/ipc'),
                Path('/ycsb'), Path('/gem5'), 901, 2))

    def test_reject_unauthorized_drift(self):
        bad = copy.deepcopy(self.m)
        bad['arms']['optimized']['env']['EP_SYNC_INTERVAL_PS'] = '10000'
        with self.assertRaises(AssertionError):
            p4.validate_manifest(bad)
        bad = copy.deepcopy(self.m)
        bad['arms']['vanilla']['env']['UBCC_BATCH_RS'] = '1'
        with self.assertRaises(AssertionError):
            p4.validate_manifest(bad)

    def test_no_missing_state_pass(self):
        self.assertFalse(p4.zero({}, p4.UB_DEBT))
        self.assertFalse(p4.zero({'outstanding': 0}, p4.UB_DEBT))
        state = dict.fromkeys(p4.UB_DEBT, 0)
        self.assertTrue(p4.zero(state, p4.UB_DEBT))
        state['tombstones'] = 1
        self.assertFalse(p4.zero(state, p4.UB_DEBT))

    def test_final_cpu_state_schema(self):
        state = dict(final=1, cpu_pending=0, cpu_pending_atomics=0, pending_release=0,
                     pending_fences=0, pending_ll=0, pending_ordinary=0)
        self.assertTrue(p4.cpu_zero(state))
        state['pending_ll'] = 1
        self.assertFalse(p4.cpu_zero(state))
        self.assertFalse(p4.cpu_zero(dict(final=1, cpu_pending=0)))

    def test_actual_launch_drift(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for arm in self.m['arms']:
                out = root / ('2n1s-%s-s901' % arm)
                out.mkdir()
                plan = p4.plan(self.m, 2, arm, out, Path('/ipc-' + arm),
                               Path('/ycsb'), Path('/gem5'), 901, 2)
                p4.save(out / 'launch.json', plan)
            self.assertTrue(p4.actual_launch_audit(root, 2))
            path = root / '2n1s-optimized-s901/launch.json'
            plan = json.loads(path.read_text())
            plan['environments']['gem5-0']['TIGON_SEED'] = '902'
            p4.save(path, plan)
            self.assertFalse(p4.actual_launch_audit(root, 2))

    def test_missing_app_evidence_fail_closed(self):
        with tempfile.TemporaryDirectory() as d:
            data = p4.inspect_node(Path(d), 0, 2, {}, {})
            self.assertFalse(any(data['checks'].values()))
            self.assertEqual(data['full_value_oracle']['status'], 'MISSING')
            self.assertEqual(data['requests'], 0)

    def test_storage_timing_negative(self):
        with tempfile.TemporaryDirectory() as d:
            obs = p4.Observer(Path(d) / 'log')
            obs.pump(io.BytesIO(b'[P3-DEVICE] id=1 op=fsync submit=1 start=2 complete=100000002 deadline=100000002 bytes=0 result=0 outstanding=0\n'))
            self.assertEqual(obs.counts['storage_completed'], 1)
            self.assertEqual(obs.counts['storage_bad'], 0)
            obs.pump(io.BytesIO(b'[P3-DEVICE] id=2 op=fsync submit=9 start=8 complete=10 deadline=10 bytes=0 result=0 outstanding=0\n'))
            self.assertEqual(obs.counts['storage_bad'], 1)

    def test_network_sample_is_not_app_delivery(self):
        with tempfile.TemporaryDirectory() as d:
            obs = p4.Observer(Path(d) / 'log')
            obs.pump(io.BytesIO(b'[TRACE-PERF] 10|0|nsim|7|0x0|RECV|src=0 dst=1\n'
                               b'[TRACE-PERF] 410010|1|nsim|7|0x0|FWD|dst=1\n'
                               b'[TRACE-PERF] 20|0|nsim|8|0x0|RECV|src=0 dst=1\n'
                               b'[TRACE-PERF] 25|1|nsim|8|0x0|FWD|dst=1\n'))
            self.assertEqual(obs.counts['network_matched'], 2)
            self.assertEqual(obs.counts['network_bad_latency'], 1)

    def test_run_receipt_on_child_failure(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            a = SimpleNamespace(seed=901, transactions=2, timeout=3, reserve_mib=2048,
                                binary=Path('/bin/false'), gem5=Path('/bin/false'))
            result = p4.execute(a, self.m, 1, 'vanilla', root, {})
            self.assertFalse(result['passed'])
            self.assertEqual(result['status'], 'FAIL')
            self.assertEqual(result['counts']['committed'], 0)
            self.assertTrue((Path(result['output']) / 'result.json').exists())

    def test_diagnostic_stats_guest_snapshot(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            node = root / 'node0'
            node.mkdir()
            (node / 'stats.txt').write_text('simTicks 100\nsimInsts 10\nsimTicks 200\nsimInsts 20\n')
            (node / 'guest.log').write_text('P4 REQUEST node=0 id=1 send_ns=1\n')
            (node / 'guest.err').write_text('ycsb initialization finished\n')
            obs = p4.Observer(root / 'gem5-0.log')
            data = p4.diagnostic_snapshot(root, {'gem5-0': obs},
                {'gem5-0': SimpleNamespace(pid=123)}, 0)
            self.assertEqual(data['nodes']['0']['stats']['simInsts'], ['20'])
            self.assertEqual(data['nodes']['0']['guest']['guest.log']['requests'], 1)

    def test_directory_atomic_rename_race(self):
        vanished = SimpleNamespace(is_file=lambda: True,
            stat=lambda: (_ for _ in ()).throw(FileNotFoundError('renamed tmp')))
        stable = SimpleNamespace(is_file=lambda: True,stat=lambda: SimpleNamespace(st_size=17))
        root = SimpleNamespace(rglob=lambda pattern: iter([vanished,stable]))
        self.assertEqual(p4.directory_bytes(root),17)


if __name__ == '__main__':
    if not Path('/.dockerenv').exists():
        raise SystemExit('Docker required')
    unittest.main()
