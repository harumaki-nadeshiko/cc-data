"""Phase1 planning/admission/identity tests; run only in the project Docker."""
import argparse
from collections import Counter
import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[2] / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import phase1_artifacts as frozen
import phase1_build_epoch as build
import r2_fix_retest
import run_phase1_wrapup_matrix as matrix
import run_single_model_regression as single_model


class Phase1MatrixTest(unittest.TestCase):
    def test_tc246_budget_counts_guard_and_token_primitives(self):
        item = dict(tc=246, topo='2n1s', stage='regression', rounds=10, entry='llsc')
        self.assertEqual(matrix.freeze_deadline(item)['timeout_sec'], 600)
        self.assertGreater(matrix.prediction(item), matrix.prediction(dict(item, entry='lse')))

    def test_regression_budget_scales_work_units(self):
        for item in r2_fix_retest.gate(1000):
            previous = 0
            for rounds in (1, 10, 100, 1000):
                row = dict(item, rounds=rounds)
                units = matrix.work_units(row)
                predicted = matrix.prediction(row)
                self.assertGreater(predicted, previous)
                self.assertAlmostEqual((predicted - matrix.STARTUP[row['topo']]) /
                                       units['total'], .25)
                previous = predicted
        a = dict(tc=241, topo='2n1s', rounds=1000, threads=1, entry='llsc')
        b = dict(a, tc=242, topo='8n1s')
        self.assertEqual(matrix.freeze_deadline(a)['timeout_sec'], 3184)
        self.assertEqual(matrix.freeze_deadline(b)['timeout_sec'], 8284)
        self.assertGreater(matrix.prediction(dict(a, threads=2)), matrix.prediction(a))

    def test_timeout_env_equals_frozen_manifest(self):
        row = next(i for i in matrix.expand() if i['stage'] == 'regression')
        row.update(matrix.freeze_deadline(row))
        env = matrix.environment(dict(row, session_id=123), Path('/out'), 'r', Path('/ipc'))
        self.assertEqual(int(env['TIMEOUT_SEC']), row['budget_contract']['timeout_sec'])

    def test_started_deadline_never_renews(self):
        row = next(i for i in matrix.expand() if i['tc'] == 241 and i['stage'] == 'regression')
        row.update(session_id=1, run_identity='a' * 64)
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            # The active run hits its original deadline even if external ETA
            # calibration changes. The manifest and TIMEOUT_SEC remain equal.
            clock = [0]
            manifests = {}
            envs = []
            proc = mock.Mock(pid=123)
            def wait(timeout):
                row['budget_calibration'] = dict(sec_per_unit=100000, source='later')
                clock[0] = 10**9
                raise matrix.subprocess.TimeoutExpired('runner', timeout)
            proc.wait.side_effect = wait
            def launch(cmd, **kwargs):
                envs.append(kwargs['env'])
                return proc
            def write(path, data):
                manifests[path.name] = copy.deepcopy(data)
            with mock.patch.object(matrix.time, 'monotonic', side_effect=lambda: clock[0]), \
                    mock.patch.object(matrix.subprocess, 'Popen', side_effect=launch), \
                    mock.patch.object(matrix, 'stop_process', return_value={}) as stop, \
                    mock.patch.object(matrix, 'process_memory', return_value=1), \
                    mock.patch.object(matrix.frozen, 'write_json', side_effect=write):
                result = matrix.execute(row, argparse.Namespace(), output, mock.Mock())
            self.assertEqual(stop.call_count, 1)
            self.assertEqual(result['timeout_sec'], manifests['matrix_item.json']['timeout_sec'])
            self.assertEqual(result['deadline_unix'], manifests['matrix_item.json']['deadline_unix'])
            self.assertEqual(int(envs[0]['TIMEOUT_SEC']), result['timeout_sec'])

    def test_disk_guard_stops_active_exact_process(self):
        row = next(i for i in matrix.expand() if i['stage'] == 'regression')
        row.update(session_id=1, run_identity='b' * 64)
        with tempfile.TemporaryDirectory() as tmp:
            disk = mock.Mock()
            disk.check.side_effect = [None, RuntimeError('ERROR_RESOURCE_DISK: injected')]
            proc = mock.Mock(pid=123)
            proc.wait.side_effect = matrix.subprocess.TimeoutExpired('runner', 5)
            proc.poll.return_value = None
            with mock.patch.object(matrix.subprocess, 'Popen', return_value=proc), \
                    mock.patch.object(matrix, 'stop_process', return_value={'stopped_pids': [123]}) as stop:
                result = matrix.execute(row, argparse.Namespace(disk_guard=disk), Path(tmp), mock.Mock())
            self.assertEqual(stop.call_count, 1)
            self.assertFalse(result['verified'])
            self.assertEqual(result['stopped_pids'], [123])
            self.assertIn('ERROR_RESOURCE_DISK', result['reason'])

    def test_disk_admission_pauses(self):
        with tempfile.TemporaryDirectory() as tmp:
            disk = matrix.DiskAdmission(Path(tmp), reserve=10**30)
            with self.assertRaisesRegex(RuntimeError, 'ERROR_RESOURCE_DISK'):
                disk.check()
            self.assertTrue(disk.paused.is_set())
    def test_single_model_regression_is_exact_90_without_full_sweep(self):
        for rounds in (10, 1000):
            items = single_model.items(rounds)
            self.assertEqual(Counter(i['tc'] for i in items), {254: 72, 264: 18})
            self.assertEqual(Counter(i['topo'] for i in items), dict.fromkeys(matrix.TOPOS, 30))
            self.assertEqual({i['rounds'] for i in items}, {rounds})
            self.assertEqual({i['slots'] for i in items}, {5, 17, 7})
            for item in items:
                for field in ('setup_cpu', 'measurement_cpu', 'final_cpu', 'setup_cpu_model',
                              'measurement_cpu_model', 'final_cpu_model'):
                    self.assertEqual(item[field], 'o3')
                self.assertEqual(item['switches_expected'], 0)
                self.assertEqual((item['watchdog_sample_sec'], item['watchdog_stall_sec']), (5, 120))

    def test_sigkill_teardown_is_polled_before_claiming_survivors(self):
        before = 'PID PPID PGID COMMAND\n100 7 100 runner\n101 100 100 gem5\n'
        tearing_down = 'PID PPID PGID STAT COMMAND\n101 1 100 R [gem5]\n'
        reaped = 'PID PPID PGID STAT COMMAND\n101 1 100 Z [gem5]\n'
        proc = mock.Mock(pid=100)
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(matrix.subprocess, 'run', side_effect=[
                    mock.Mock(stdout=before), mock.Mock(stdout=tearing_down),
                    mock.Mock(stdout=reaped)]), \
                mock.patch.object(matrix.os, 'kill') as kill, \
                mock.patch.object(matrix.time, 'sleep'):
            result = matrix.stop_process(proc, Path(tmp))
        self.assertEqual(result['stopped_pids'], [100, 101])
        self.assertEqual(kill.call_count, 2)
        self.assertEqual(result['remaining_pids'], [101])

    def test_exact_558_configurations_and_3396_runs(self):
        configs = matrix.configurations()
        self.assertEqual(len(configs), 558)
        self.assertEqual(Counter(i['tc'] for i in configs),
                         {254: 72, 256: 90, 257: 90, 258: 90, 259: 90,
                          260: 54, 261: 9, 262: 27, 263: 18, 264: 18})
        self.assertEqual(Counter(i['topo'] for i in configs), dict.fromkeys(matrix.TOPOS, 186))
        self.assertEqual(Counter(i['arm'] for i in configs), dict.fromkeys(matrix.ARMS, 186))
        self.assertTrue(all(i['tc'] != 255 for i in configs))
        runs = matrix.expand()
        self.assertEqual(Counter(i['stage'] for i in runs),
                         {'short': 558, 'formal': 2790, 'regression': 48})
        self.assertEqual(len({i['item_id'] for i in runs}), 3396)
        short = [i for i in runs if i['stage'] == 'short']
        self.assertEqual({(i['seed'], i['rounds']) for i in short}, {(101, 1000)})
        formal = [i for i in runs if i['stage'] == 'formal']
        for config in configs:
            group = [i for i in formal if i['config_id'] == config['config_id']]
            self.assertEqual({i['seed'] for i in group}, set(matrix.SEEDS))
            self.assertEqual({i['rounds'] for i in group},
                             {1000 if config['tc'] in (254, 260, 264) else 100000})
        litmus = [i for i in formal if 256 <= i['tc'] <= 259]
        self.assertEqual((len(litmus), sum(i['rounds'] for i in litmus)), (1800, 180000000))
        self.assertTrue(all(i['single_lifecycle'] for i in runs))
        self.assertEqual({i['entry'] for i in runs if i['stage'] != 'regression'}, {'ordinary'})

    def test_variants_scopes_and_monitor_not_extra_entry_dimension(self):
        configs = matrix.configurations()
        for tc in range(256, 260):
            one = [i for i in configs if i['tc'] == tc and i['topo'] == '2n1s' and i['arm'] == 'optimized']
            self.assertEqual(len(one), 10)
            self.assertEqual({i['variant'] for i in one if i['domain'] == 'split-ISH'}, set(matrix.VARIANTS))
            self.assertEqual({i['variant'] for i in one if i['domain'] == 'wide-ISH'}, {'dmb-ish', 'dsb-ish'})
        monitor = [i for i in configs if i['tc'] == 254 and i['topo'] == '8n1s' and i['arm'] == 'ha-vi']
        self.assertEqual({(i['variant'], i['monitor']) for i in monitor},
                         {(v, mode) for v in ('context', 'migration', 'drain', 'pending-ll')
                          for mode in ('legacy', 'token')})

    def test_regression_is_exact_old48_without_full_m1_m2_expansion(self):
        original = r2_fix_retest.gate(1000)
        actual = [i for i in matrix.expand() if i['stage'] == 'regression']
        self.assertEqual(len(actual), 48)
        for old, new in zip(original, actual):
            for key, value in old.items():
                self.assertEqual(new[key], 'regression-' + value if key == 'item_id' else value)
            self.assertEqual(new['cpu_model'], 'timing')
        tc255 = [i for i in actual if i['tc'] == 255]
        self.assertEqual(len(tc255), 3)
        self.assertTrue(all(i['topo'] == '8n1s' and i['llsc_mode'] == 'legacy' for i in tc255))

    def test_four_real_roles_and_all_endpoint_manifest(self):
        expected = {'2n1s': [(0, 0), (1, 0), (0, 1), (1, 1)],
                    '2n2s': [(0, 0), (1, 0), (0, 2), (1, 2)],
                    '8n1s': [(0, 0), (1, 0), (2, 0), (3, 0)]}
        for topo in matrix.TOPOS:
            mapping = matrix.cpu_mapping(topo, 4)
            self.assertEqual([(r['node'], r['cpu']) for r in mapping['cpu_roles']], expected[topo])
            n, s = matrix.topology(topo)
            self.assertEqual(len(mapping['expected_cpus'].split(',')), n * 4)
            self.assertEqual(len(mapping['expected_homes'].split(',')), n * s)
        one = next(i for i in matrix.expand() if i['tc'] == 259 and i['topo'] == '2n1s')
        self.assertEqual((one['threads'], one['roles'], one['cpu_model']), (2, 4, 'o3'))

    def test_shards_are_stable_mixed_topology_labels_not_separate_pools(self):
        first = matrix.expand()
        self.assertEqual([(i['item_id'], i['shard']) for i in first],
                         [(i['item_id'], i['shard']) for i in matrix.expand()])
        self.assertEqual({i['shard'] for i in first}, set(range(8)))
        for shard in range(8):
            self.assertEqual({i['topo'] for i in first if i['shard'] == shard}, set(matrix.TOPOS))

    def test_frozen_deadline_formula_not_tick_progress(self):
        item = dict(tc=260, topo='8n1s', stage='short', rounds=1000, variant='dsb-osh')
        deadline = matrix.freeze_deadline(item, 800)
        self.assertEqual(deadline['timeout_sec'], 24000)
        self.assertEqual((deadline['watchdog_sample_sec'], deadline['watchdog_stall_sec']), (5, 120))
        self.assertGreater(deadline['stage_ticks'], 0)
        self.assertEqual(deadline, matrix.freeze_deadline(dict(item, tick=10**20), 800))
        self.assertEqual(matrix.freeze_deadline(dict(item, tc=256), 1)['timeout_sec'], 180)

    def test_runtime_env_has_ordinary_contract_and_ignores_ambient_flags(self):
        item = next(i for i in matrix.expand() if i['tc'] == 259 and i['topo'] == '2n1s')
        item = dict(item, session_id=123)
        with mock.patch.dict(matrix.os.environ, {'EP_ORDER_VARIANT': 'wrong', 'EP_DIRECT_FWD': '1',
                                               'M1_ROUNDS': '7', 'EP_GEM5_DEBUG_FLAGS': 'Wrong',
                                               'UBCC_METADATA_SIZE': 'bogus'}):
            env = matrix.environment(item, Path('/run'), 'identity', Path('/ipc'))
        self.assertEqual(env['EP_OUTER_ORDER'], '1')
        self.assertEqual(env['EP_CPU_MODEL'], 'o3')
        self.assertEqual(env['M1_THREADS_PER_NODE'], '2')
        self.assertEqual(env['EP_ORDER_ROLE_MAP'], item['role_map'])
        for key in ('EP_ORDER_ROUNDS', 'M1_ROUNDS', 'EP_SE_TEST_ROUNDS'):
            self.assertEqual(env[key], '1000')
        self.assertEqual(env['EP_ORDER_TC'], '259')
        self.assertEqual(env['EP_ORDER_SEED'], '101')
        self.assertEqual(env['EP_DIRECT_FWD'], '0')
        self.assertNotIn('EP_GEM5_DEBUG_FLAGS', env)
        self.assertNotIn('UBCC_METADATA_SIZE', env)
        regression = next(i for i in matrix.expand() if i['tc'] == 255)
        env = matrix.environment(dict(regression, session_id=123), Path('/run'), 'id', Path('/ipc'))
        self.assertEqual(env['EP_CPU_MODEL'], 'timing')
        self.assertEqual(env['EP_SE_PRIMITIVES'], '1')
        self.assertEqual(env['M1_LLSC_MODE'], 'legacy')
        for tc in (254, 260, 263):
            entry = next(i for i in matrix.expand() if i['tc'] == tc)
            env = matrix.environment(dict(entry, session_id=123), Path('/run'), 'id', Path('/ipc'))
            self.assertEqual(env['EP_SE_PRIMITIVES'], '1')
            if tc == 263:
                self.assertEqual(env['M1_LLSC_MODE'], 'token')

    def test_feature_cluster_all_short_and_regression_gate(self):
        clusters = {'tc256': ['short-a', 'short-b']}
        item = dict(stage='formal', cluster='tc256')
        statuses = {'short-a': dict(status='PASS'), 'old48': dict(status='PASS')}
        self.assertEqual(matrix.dependency_state(item, clusters, ['old48'], statuses)[0], 'WAIT')
        statuses['short-b'] = dict(status='PASS')
        self.assertEqual(matrix.dependency_state(item, clusters, ['old48'], statuses)[0], 'READY')
        statuses['short-b'] = dict(status='FAIL')
        self.assertEqual(matrix.dependency_state(item, clusters, ['old48'], statuses),
                         ('BLOCKED', ['short-b']))
        self.assertEqual(matrix.dependency_state(dict(stage='short'), clusters, ['old48'], {})[0], 'READY')

    def sample_dag(self):
        def spec(name, stage, topo, cluster, predicted):
            item = dict(item_id=name, config_id=name, stage=stage, topo=topo, cluster=cluster,
                        tc=256 if cluster == 'tc256' else 257, rounds=1000, variant='relaxed',
                        shard=0, predicted_sec=predicted)
            item.update(matrix.legacy.resources(item))
            return item
        return [spec('slow-short', 'short', '8n1s', 'tc256', 800),
                spec('fast-short', 'short', '2n1s', 'tc257', 200),
                spec('formal-slow', 'formal', '8n1s', 'tc256', 800),
                spec('formal-fast', 'formal', '2n1s', 'tc257', 200),
                spec('old48', 'regression', '2n1s', 'regression48', 300)]

    def test_dynamic_cluster_unlock_before_unrelated_slow_short_finishes(self):
        release_slow = threading.Event()
        formal_started = threading.Event()
        def fake_execute(item, *unused):
            if item['item_id'] == 'slow-short':
                self.assertTrue(formal_started.wait(3), 'formal waited for unrelated short batch')
                release_slow.set()
            elif item['item_id'] == 'formal-fast':
                formal_started.set()
            return dict(item, status='PASS', elapsed_sec=.01)
        args = argparse.Namespace(jobs=3, slots=27, ram_gib=40)
        with mock.patch.object(matrix, 'execute', side_effect=fake_execute):
            rows = list(matrix.schedule(self.sample_dag(), args, None, None))
        self.assertTrue(release_slow.is_set())
        self.assertEqual(len(rows), 5)

    def test_failed_cluster_never_launches_formal_and_other_cluster_continues(self):
        launched = []
        def fake_execute(item, *unused):
            launched.append(item['item_id'])
            return dict(item, status='FAIL' if item['item_id'] == 'slow-short' else 'PASS', elapsed_sec=.01)
        args = argparse.Namespace(jobs=3, slots=27, ram_gib=40)
        with mock.patch.object(matrix, 'execute', side_effect=fake_execute):
            rows = list(matrix.schedule(self.sample_dag(), args, None, None))
        self.assertNotIn('formal-slow', launched)
        self.assertIn('formal-fast', launched)
        row = next(r for r in rows if r['item_id'] == 'formal-slow')
        self.assertEqual(row['status'], 'BLOCKED')
        self.assertEqual(row['blocked_by'], ['slow-short'])

    def test_lpt_backfill_and_both_budgets_with_jobs_cap(self):
        for jobs, slots, ram in ((76, 384, 700), (4, 22, 32), (2, 384, 700)):
            items = []
            for n, topo in enumerate(('8n1s', '2n2s', '2n1s') * 8):
                item = dict(item_id=str(n), stage='short', cluster='tc256', tc=256,
                            topo=topo, rounds=1000, variant='ar', shard=n % 8,
                            predicted_sec={'8n1s': 800, '2n2s': 300, '2n1s': 200}[topo])
                item.update(matrix.legacy.resources(item))
                items.append(item)
            active = []
            order = []
            lock = threading.Lock()
            def fake_execute(item, *unused):
                with lock:
                    active.append(item)
                    order.append(item['topo'])
                    self.assertLessEqual(sum(i['slots'] for i in active), slots)
                    self.assertLessEqual(sum(i['ram_gib'] for i in active), ram)
                    self.assertLessEqual(len(active), jobs)
                time.sleep(.01)
                with lock:
                    active.remove(item)
                return dict(item, status='PASS', elapsed_sec=.01)
            with mock.patch.object(matrix, 'executor_rss_kib', return_value=0), \
                    mock.patch.object(matrix, 'execute', side_effect=fake_execute):
                rows = list(matrix.schedule(items, argparse.Namespace(jobs=jobs, slots=slots, ram_gib=ram), None, None))
            self.assertEqual(len(rows), 24)
            self.assertEqual(order[0], '8n1s')
            if slots == 22:
                # 8n1s leaves five slots: skip 2n2s and backfill 2n1s.
                self.assertEqual(order[1], '2n1s')

    def fake_epoch(self, items):
        artifacts = {i['workload']: 'a' * 64 for i in items}
        return dict(status='PASS', artifacts=artifacts,
                    identity=dict(source_sha256='s' * 64, binary_sha256='b' * 64, model_sha256='m' * 64))

    def test_resume_requires_every_identity_and_carries_durable_pass(self):
        items = matrix.expand()[:3]
        bound = matrix.bind_identity(items, self.fake_epoch(items))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'manifest.json').write_text(json.dumps(bound))
            stale = dict(bound[0], status='FAIL', reason='old')
            (root / 'results.json').write_text(json.dumps([stale]))
            log = root / 'runs' / 'attempt'
            log.mkdir(parents=True)
            passed = dict(bound[0], status='PASS', verified=True, exit_code=0)
            (log / 'result.json').write_text(json.dumps(passed))
            with mock.patch.object(frozen, 'repo_path', side_effect=lambda p: Path(p)):
                self.assertEqual(set(matrix.resume_passes(root, bound)), {bound[0]['item_id']})
                for key in ('source_sha256', 'binary_sha256', 'model_sha256', 'config_sha256', 'workload_sha256'):
                    bad = copy.deepcopy(passed)
                    bad['identity'][key] = 'wrong'
                    (log / 'result.json').write_text(json.dumps(bad))
                    with self.assertRaisesRegex(ValueError, 'identity mismatch'):
                        matrix.resume_passes(root, bound)
                bad = dict(passed, seed=211)
                (log / 'result.json').write_text(json.dumps(bad))
                with self.assertRaisesRegex(ValueError, 'parameters differ'):
                    matrix.resume_passes(root, bound)
                (log / 'result.json').write_text(json.dumps(dict(passed, verified=False)))
                with self.assertRaisesRegex(ValueError, 'verifier/exit receipt'):
                    matrix.resume_passes(root, bound)

    def test_identity_and_session_stable_but_all_semantic_changes_invalidate(self):
        items = matrix.expand()[:2]
        epoch = self.fake_epoch(items)
        bound = matrix.bind_identity(items, epoch)
        self.assertEqual(bound, matrix.bind_identity(items, epoch))
        self.assertNotEqual(bound[0]['run_identity'], bound[1]['run_identity'])
        for key, value in (('seed', 211), ('rounds', 1), ('variant', 'ar'),
                           ('cpu_model', 'timing'), ('domain', 'wide-ISH')):
            changed = matrix.bind_identity([dict(items[0], **{key: value})], epoch)[0]
            self.assertNotEqual(changed['run_identity'], bound[0]['run_identity'])
        changed = matrix.bind_identity([dict(items[0], predicted_sec=12345)], epoch)[0]
        self.assertEqual(changed['run_identity'], bound[0]['run_identity'])

    def test_blocked_and_failed_hash_cannot_be_green(self):
        item = dict(item_id='id', index=0, stage='formal')
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            summary = matrix.persist(output, [item], {'id': matrix.blocked(item, ['short'])},
                                     dict(final_hash_check='PASS'))
            self.assertEqual(summary['counts']['BLOCKED'], 1)
            self.assertEqual(summary['status'], 'FAIL')
            self.assertFalse(summary['phase1_complete'])
            self.assertIn('BLOCKED', (output / 'results.csv').read_text())
            summary = matrix.persist(output, [item], {'id': dict(item, status='PASS')},
                                     dict(final_hash_check='FAIL'))
            self.assertFalse(summary['phase1_complete'])

    def test_single_epoch_build_lists_all_topos_runtime_workloads_and_old255(self):
        workloads = set(build.workloads())
        for tc in (254,) + tuple(range(256, 265)):
            self.assertTrue({(tc, 2, 1), (tc, 8, 1), (tc, 2, 2)} <= workloads)
        self.assertEqual({row for row in workloads if row[0] == 255}, {(255, 8, 1)})
        self.assertIn('outer_order', build.REFERENCE_SOURCES)
        with mock.patch.dict(matrix.os.environ, {}, clear=True):
            self.assertEqual(build.parser().parse_args([]).jobs, 64)
        args = matrix.parser().parse_args(['--output', 'logs/phase1'])
        self.assertEqual((args.slots, args.jobs), (384, 76))

    def test_runtime_mapping_matches_canonical_workload_integration(self):
        # Protect the actual process/CPU mapping contract across owner changes.
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from test_e2e import memory_order_config
        for item in matrix.configurations():
            nodes, sockets = matrix.topology(item['topo'])
            env = {'EP_ORDER_TC': str(item['tc']), 'EP_ORDER_VARIANT': item['variant'],
                   'EP_ORDER_DOMAIN': item['domain'], 'EP_ORDER_ROLES': str(item['roles']),
                   'EP_ORDER_ROLE_MAP': item['role_map'], 'M1_THREADS_PER_NODE': str(item['threads'])}
            with mock.patch.dict(matrix.os.environ, env, clear=True):
                actual = memory_order_config(item['tc'], nodes, sockets)
            for key in ('roles', 'threads', 'role_map', 'expected_cpus', 'expected_homes'):
                self.assertEqual(actual[key], item[key], (item['config_id'], key))

    def test_artifact_guard_rejects_binary_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            names = ('build/ARM/gem5.opt', 'build/bin/ubio', 'build/bin/networksim',
                     'build/bin/barrier_manager', 'build/m1/workloads/tc256_2n1s.elf')
            for name in names:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'frozen')
            epoch = dict(artifacts={name: frozen.sha256(root / name) for name in names})
            guard = frozen.FrozenArtifacts(epoch, root)
            guard.check(names[-1])
            (root / names[1]).write_bytes(b'new build')
            with self.assertRaisesRegex(ValueError, 'frozen artifact changed'):
                guard.check(names[-1])

    def test_litmus_distribution_keeps_allowed_weak_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            node = output / 'node0'
            node.mkdir()
            (node / 'simout_n0').write_text(
                '[LITMUS-RESULT] tc=257 iteration=0 a=0 b=0\n'
                '[LITMUS-RESULT] tc=257 iteration=1 a=1 b=0\n')
            record = dict(tc=257, guest_output=str(output))
            matrix.aggregate_litmus(record)
            self.assertEqual(record['litmus_distribution'], {'0,0': 1, '1,0': 1})
            self.assertEqual(record['litmus_observed_iterations'], 2)

    def test_model_build_gate_uses_official_helper_and_honest_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            epoch = build.Epoch(Path(tmp))
            args = argparse.Namespace(herd_source=None, herd=None, herd_bootstrap=None)
            def failed_run(name, command, env=None):
                epoch.gates[name] = dict(status='FAIL', command=command)
                return epoch.gates[name]
            with mock.patch.object(epoch, 'run', side_effect=failed_run) as run:
                epoch.model(args)
            self.assertEqual(epoch.gates['model']['status'], 'FAIL')
            self.assertIn('phase1_herd_gate.sh', str(run.call_args[0][1]))


if __name__ == '__main__':
    unittest.main()
