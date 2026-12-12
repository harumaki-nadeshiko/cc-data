import unittest
import tempfile
from pathlib import Path
from protocol_watchdog import Progress, REQUIRED_COUNTERS, HOME_NATIVE_LIVE
from protocol_watchdog import LogReader


class WatchdogTests(unittest.TestCase):
    def test_chunked_backlog_long_record_and_inode_replacement(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'stderr.log'
            record = b'[OUTER-ORDER] event=accept session=1 node=0 cpu=0 generation=1 seq=9\n'
            path.write_bytes(b'x\n' * 32760 + record)
            p = Progress(0, expected=dict(nodes=1))
            reader = LogReader(lambda: [path], p)
            original = Path.open
            class Bounded:
                def __init__(self, stream): self.stream = stream
                def __enter__(self): self.stream.__enter__(); return self
                def __exit__(self, *a): return self.stream.__exit__(*a)
                def read(self, n=-1):
                    if not 0 < n <= 65536: raise AssertionError('unbounded read')
                    return self.stream.read(n)
                def __getattr__(self, name): return getattr(self.stream, name)
            with mock.patch.object(Path, 'open', autospec=True,
                    side_effect=lambda path, *a, **k: Bounded(original(path, *a, **k))):
                reader.scan()
            self.assertEqual(len(p.pending), 1)
            replacement = path.with_suffix('.new')
            replacement.write_bytes(b'y' * path.stat().st_size)
            replacement.replace(path)
            with self.assertRaisesRegex(ValueError, 'replaced/truncated'):
                reader.scan()
            reader = LogReader(lambda: [path], Progress(0))
            reader.scan()
            self.assertIsNone(reader.progress.failure)

    def test_stop_rereads_previously_scanned_file_and_final_fragment(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'stderr.log'
            path.write_text('[OUTER-ORDER] event=accept session=1 node=0 cpu=0 generation=1 seq=9\n')
            p=Progress(0, expected=dict(nodes=1))
            reader=LogReader(lambda:[path], p)
            reader.scan()
            self.assertEqual(len(p.pending), 1)
            with path.open('a') as stream:
                stream.write('[OUTER-ORDER] event=cpu_return session=1 node=0 cpu=0 generation=1 seq=9')
            receipts=reader.drain()
            self.assertFalse(p.pending)
            self.assertEqual(receipts[str(path)][2], receipts[str(path)][3])

    def test_stable_eof_rejects_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'stderr.log'
            path.write_text('original protocol evidence\n')
            reader=LogReader(lambda:[path], Progress(0))
            reader.scan()
            path.write_text('')
            with self.assertRaisesRegex(ValueError, 'replaced/truncated'):
                reader.drain()

    def test_four_thread_cas_clrex_completion_uses_real_cpu_identity(self):
        p=Progress(0)
        source='/logs/gem5_tc241_node0/stderr.log'
        for thread in range(4):
            cpu=2*thread+1
            p.consume(source,f'[LLSC-CONTEXT] seq_cpu={cpu} context={3-thread} seq=system.cpu{thread}.data_sequencer',0)
            p.consume(source,f'[ATOMIC-CPU] phase=INVOKE node=0 cpu={cpu} invocation=1 op=3',1)
            p.consume(source,f'[ATOMIC-CPU] phase=RETURN node=0 cpu={cpu} invocation=1 op=3 success=1',2)
        # CAS mismatch exits with CLREX and no SC packet. Its guest OP is the
        # actual logical endpoint; completing thread 3 cannot hide thread 2.
        p.consume('guest','[M1-OP] node=0 thread=3 generation=0 errors=0',100)
        self.assertNotIn(('0','7'),p.thread_pending)
        self.assertFalse(p.thread_pending)  # primitive LL never creates a logical operation
        for thread in range(3):
            p.consume('guest',f'[M1-OP] node=0 thread={thread} generation=0 errors=0',110)
        self.assertFalse(p.thread_pending)
        self.assertIsNone(p.check(121,1000))
    def test_failed_sc_handshake_round_clears_only_finished_invocation(self):
        p=Progress(0)
        p.consume('cpu','[ATOMIC-CPU] phase=INVOKE node=0 cpu=1 invocation=1 op=3',1)
        p.consume('cpu','[ATOMIC-CPU] phase=RETURN node=0 cpu=1 invocation=1 op=3 success=1',2)
        p.consume('guest','[SE-COLD] node=0 attempt=1 status=1',100)
        self.assertEqual(p.business,0)
        p.consume('guest','[SE-ROUND] node=0 round=1 errors=0',110)
        self.assertEqual(p.business,1)
        self.assertFalse(p.thread_pending)
        p.consume('guest','[SE-ROUND] node=0 round=2 errors=1',220)
        self.assertIn('FAIL_LIVENESS_STALL',p.check(230,1000))
    def test_retry_ll_failed_sc_do_not_extend_life(self):
        p = Progress(0)
        p.consume('cpu', '[ATOMIC-CPU] phase=INVOKE node=0 cpu=0 invocation=1 op=3', 1)
        for i in range(2, 120):
            p.consume('cpu', f'[ATOMIC-CPU] phase=RETURN node=0 cpu=0 invocation={i} op=3 success=1', i)
            p.consume('cpu', f'[ATOMIC-CPU] phase=RETURN node=0 cpu=0 invocation={i} op=4 success=0', i)
            p.consume('home', f'[ATOMIC] phase=REPLAY tick={i} op=3', i)
        self.assertIn('FAIL_LIVENESS_STALL', p.check(120, 1000))

    def test_logical_mismatch_counts_but_duplicate_does_not(self):
        p = Progress(0)
        line = '[M1-OP] node=0 thread=0 generation=0 old=1'
        p.consume('guest', line, 100)
        p.consume('guest', line, 200)
        self.assertIsNone(p.check(219, 1000))
        self.assertIn('FAIL_LIVENESS_STALL', p.check(220, 1000))

    def test_one_starved_cpu_is_not_hidden_by_other_returns(self):
        p = Progress(0)
        p.consume('cpu', '[ATOMIC-CPU] phase=INVOKE node=0 cpu=0 invocation=1 op=3', 1)
        p.consume('guest', '[M1-OP] node=1 thread=0 generation=50', 120)
        self.assertIn('FAIL_THREAD_STARVATION', p.check(121, 1000))

    def test_expiry_fails_immediately(self):
        p = Progress(0)
        p.consume('home', '[UBCC-STATE] turn_expiries=1', 1)
        self.assertIn('FAIL_PROTOCOL_STALL', p.check(1, 1000))

    def test_forever_retrying_thread_not_hidden_by_global_success(self):
        p=Progress(0)
        p.consume('guest','[LOGICAL-OP] phase=BEGIN node=0 cpu=0 tc=249 round=0 stage=main role=0 operation=retry',0)
        for i in range(1,125):
            p.consume('cpu',f'[ATOMIC-CPU] phase=INVOKE node=0 cpu=0 invocation={i} op=3',i)
            p.consume('cpu',f'[ATOMIC-CPU] phase=RETURN node=0 cpu=0 invocation={i} op=3 success=1',i)
            p.consume('guest',f'[M1-OP] node=1 thread=0 generation={i}',i)
        self.assertIn('FAIL_THREAD_STARVATION',p.check(125,1000))

    def test_logical_terminal_before_begin_does_not_resurrect(self):
        for order in (('RETURN', 'BEGIN'), ('BEGIN', 'RETURN')):
            p = Progress(0)
            for phase in order:
                p.consume('guest', '[LOGICAL-OP] phase=%s session=1 node=0 socket=0 cpu=1 contextGeneration=4 tc=252 round=0 stage=main role=0 operation=cancel' % phase, 1)
            self.assertFalse(p.thread_pending)
            p.consume('cpu', '[ATOMIC-CPU] phase=INVOKE node=0 cpu=1 invocation=1 op=3', 2)
            self.assertTrue(p.pending)  # logical terminal cannot hide a missing primitive return
            self.assertIn('live CPU', p.finish())

    def test_guest_first_and_protocol_first_ll_cancel_close_identically(self):
        guest = '[SE-ROUND] node=0 round=1 errors=0'
        protocol = ['[ATOMIC-CPU] phase=INVOKE node=0 cpu=1 invocation=1 op=3',
                    '[ATOMIC-CPU] phase=RETURN node=0 cpu=1 invocation=1 op=3 success=1']
        for lines in ([guest] + protocol, protocol + [guest]):
            p = Progress(0)
            for line in lines:
                p.consume('log', line, 1)
            self.assertFalse(p.pending)
            self.assertFalse(p.thread_pending)
            self.assertEqual(p.business, 1)

    def test_litmus_progress_deduplicates_identity_not_text_or_source(self):
        p = Progress(0)
        p.consume('guest', '[LITMUS_ITERATION_DONE] tc=257 iteration=0 errors=0 tick=1', 10)
        p.consume('mirrored-guest', '[LITMUS_ITERATION_DONE] tc=257 iteration=0 errors=0 tick=999 retry=2', 100)
        self.assertEqual(p.business, 1)
        self.assertIn('FAIL_LIVENESS_STALL', p.check(130, 1000))

    def test_each_stage_has_distinct_round_identity(self):
        p = Progress(0)
        for stage in ('capacity-1', 'capacity-2', 'capacity-default'):
            p.consume('guest', '[ORDER_ROUND_DONE] tc=262 stage=%s round=0 errors=0' % stage, 1)
        self.assertEqual(p.business, 3)

    def test_retry_and_growing_tick_do_not_renew_ordinary_stage(self):
        p = Progress(0, stage_ticks=100, stage_seconds=30)
        prefix = '[ORDER-TRANSACTION] session=1 node=0 cpu=0 contextGeneration=1 orderSeq=1 childId=c kind=clear '
        p.consume('ep', prefix + 'phase=REGISTER tick=1', 1)
        for i in range(2, 32):
            p.consume('ep', prefix + 'phase=RETRY tick=%d' % i, i)
            p.consume('guest', '[ORDER_ROUND_DONE] tc=261 round=%d stage=writer errors=0' % i, i)
        self.assertIn('fixed stage deadline', p.check(31, 1000))

    def test_repeated_stage_entry_does_not_reset_first_stage_age(self):
        p = Progress(0, stage_seconds=10)
        prefix = '[ORDER-OBLIGATION] session=1 node=0 cpu=0 contextGeneration=1 orderSeq=1 childId=c kind=publication '
        p.consume('ep', prefix + 'phase=WAIT_ACK tick=1', 1)
        p.consume('ep', prefix + 'phase=WAIT_DATA tick=2', 2)
        p.consume('ep', prefix + 'phase=WAIT_ACK tick=9', 9)
        self.assertIn('fixed stage deadline', p.check(11, 1000))

    def test_transaction_ticks_use_only_the_same_process_clock(self):
        p = Progress(0, stage_ticks=100)
        p.consume('ep', '[ORDER-TRANSACTION] session=1 node=0 cpu=0 contextGeneration=1 orderSeq=1 phase=REGISTER tick=1', 1)
        p.consume('unrelated-home', '[UBCC-STATE] tick=999999', 2)
        self.assertIsNone(p.check(2, 1000))
        p.consume('ep', '[EP-STATE] tick=102', 3)
        self.assertIn('fixed stage deadline', p.check(3, 1000))

    def test_fence_per_pe_cut_age_not_hidden_by_other_pe_progress(self):
        p = Progress(0, stage_seconds=20)
        fence = '[ORDER-FENCE] session=1 node=0 cpu=0 contextGeneration=1 fenceId=1 cutSeq=7 kind=dmb domain=osh accessClass=all '
        p.consume('ep', fence + 'phase=BEGIN tick=1', 1)
        p.consume('guest', '[ORDER_ROUND_DONE] tc=264 round=1 stage=osh errors=0', 20)
        p.consume('ep', fence + 'phase=RETRY tick=20', 20)
        self.assertIn('pending cut', p.check(21, 1000))

    def test_fence_return_is_stable_deduplicated_business(self):
        p = Progress(0)
        fence = ' session=1 node=0 cpu=0 contextGeneration=1 fenceId=1 cutSeq=7 kind=dsb domain=sy accessClass=all'
        p.consume('ep', '[ORDER-FENCE] phase=BEGIN tick=1' + fence, 1)
        p.consume('ep', '[FENCE_RETURN] pending=0 retireCount=1 tick=2' + fence, 2)
        p.consume('mirror', '[FENCE_RETURN] pending=0 retireCount=1 tick=3' + fence, 90)
        self.assertEqual(p.business, 1)
        self.assertFalse(p.cuts)
        self.assertIn('FAIL_LIVENESS_STALL', p.check(122, 1000))

    def test_a2_full_return_then_compact_alias_preserves_canonical_proof(self):
        p = Progress(0)
        identity = ' session=1 node=0 cpu=0 contextGeneration=1 fenceId=1 cutSeq=7'
        descriptor = ' kind=dsb domain=sy accessClass=all'
        p.consume('ep', '[ORDER-FENCE] phase=BEGIN tick=1' + identity + descriptor, 1)
        p.consume('ep', '[ORDER-FENCE] phase=RETURN pending=0 retireCount=1 tick=2' + identity + descriptor, 2)
        p.consume('ep', '[FENCE_RETURN] tick=2' + identity, 2)
        self.assertIsNone(p.failure)
        self.assertEqual(p.business, 1)
        self.assertFalse(p.cuts)
        p.consume('ep', '[FENCE_RETURN] tick=3' + identity + ' kind=dmb', 3)
        self.assertIn('changed cut', p.failure)

    def test_a2_alias_cannot_hide_live_cut_or_duplicate_retirement(self):
        for invalid in ('pending=1', 'retireCount=2'):
            p = Progress(0)
            identity = ' session=1 node=0 cpu=0 contextGeneration=1 fenceId=1 cutSeq=7'
            descriptor = ' kind=dsb domain=sy accessClass=all'
            p.consume('ep', '[ORDER-FENCE] phase=BEGIN tick=1' + identity + descriptor, 1)
            p.consume('ep', '[ORDER-FENCE] phase=RETURN pending=0 retireCount=1 tick=2' + identity + descriptor, 2)
            p.consume('ep', '[FENCE_RETURN] tick=2 ' + invalid + identity, 2)
            self.assertIn('live cut/duplicate retirement', p.failure)

    def test_fence_retry_cannot_change_cut(self):
        p = Progress(0)
        prefix = '[ORDER-FENCE] session=1 node=0 cpu=0 contextGeneration=1 fenceId=1 kind=dmb domain=osh accessClass=all '
        p.consume('ep', prefix + 'phase=BEGIN cutSeq=7', 1)
        p.consume('ep', prefix + 'phase=RETRY cutSeq=8', 2)
        self.assertIn('changed fence descriptor', p.check(2, 1000))

    def test_orphan_fence_return_cannot_be_business_progress(self):
        p = Progress(0)
        p.consume('ep', '[FENCE_RETURN] session=1 node=0 cpu=0 contextGeneration=1 fenceId=1 cutSeq=7 kind=dmb domain=sy accessClass=all pending=0', 1)
        self.assertEqual(p.business, 0)
        self.assertIn('no corresponding invocation', p.check(1, 1000))

    def test_native_sequencer_and_ep_invocations_are_tracked(self):
        p = Progress(0, stage_seconds=20)
        source = '/logs/gem5_tc260_node1/stderr.log'
        p.consume(source, '[OUTER-ORDER] event=accept session=1 node=1 cpu=3 generation=2 seq=9 tick=1', 1)
        p.consume(source, '[OUTER-ORDER] event=cpu_return session=1 node=1 cpu=3 generation=2 seq=9 tick=2', 2)
        self.assertFalse(p.pending)
        p.consume(source, '[ORDER-FENCE] phase=INVOKE cpu=3 context=0 generation=2 id=1 cut=9 kind=dsb option=15 tick=3', 3)
        p.consume('guest', '[ORDER_ROUND_DONE] tc=260 round=2 stage=clear errors=0', 22)
        self.assertIn('native PE pending cut', p.check(23, 1000))

    def test_squashed_cpu_cancel_does_not_hide_pending_publication(self):
        p = Progress(0)
        identity = ' session=1 node=0 cpu=0 generation=1 seq=1 tick=1'
        child = ' session=1 node=0 cpu=0 contextGeneration=1 orderSeq=1 childId=c kind=local-publication tick=1'
        p.consume('ep', '[OUTER-ORDER] event=accept' + identity, 1)
        p.consume('ep', '[ORDER-OBLIGATION] phase=REGISTER' + child, 1)
        p.consume('ep', '[OUTER-ORDER] event=cpu_cancel' + identity, 2)
        self.assertFalse(p.pending)
        self.assertTrue(p.transactions)
        self.assertEqual(p.business, 0)
        p.consume('ep', '[ORDER-OBLIGATION] phase=COMPLETE proof=LoadComplete' + child, 3)
        self.assertFalse(p.transactions)
        self.assertEqual(p.business, 0)

    def test_direct_squash_cancels_only_its_own_local_child(self):
        p = Progress(0)
        child = ' session=1 node=0 cpu=0 contextGeneration=1 orderSeq=1 kind=local-publication tick=1'
        p.consume('ep', '[ORDER-OBLIGATION] phase=REGISTER childId=a' + child, 1)
        p.consume('ep', '[ORDER-OBLIGATION] phase=REGISTER childId=b' + child, 1)
        p.consume('ep', '[ORDER-OBLIGATION] phase=CANCEL childId=a proof=Squash' + child, 2)
        self.assertEqual(len(p.transactions), 1)
        self.assertEqual(p.business, 0)

    def test_delayed_completion_cannot_erase_missed_deadline(self):
        p = Progress(0, stage_seconds=10, stage_ticks=10)
        identity = ' session=1 node=0 cpu=0 contextGeneration=1 orderSeq=1 childId=c kind=clear'
        p.consume('ep', '[ORDER-OBLIGATION] phase=REGISTER tick=1' + identity, 1)
        p.consume('ep', '[ORDER-OBLIGATION] phase=COMPLETE proof=ClearAck tick=12' + identity, 12)
        self.assertIn('after fixed stage deadline', p.check(12, 1000))

    def test_ingestion_delay_does_not_make_late_terminal(self):
        p = Progress(0, stage_seconds=10, stage_ticks=100)
        identity = ' session=1 node=0 cpu=0 contextGeneration=1 orderSeq=1 childId=c kind=clear'
        p.consume('ep', '[ORDER-OBLIGATION] phase=REGISTER tick=1' + identity, 1)
        p.consume('ep', '[ORDER-OBLIGATION] phase=COMPLETE proof=ClearAck tick=2' + identity, 1000)
        self.assertIsNone(p.failure)
        self.assertFalse(p.transactions)
        self.assertFalse(p.transaction_stages)

    def test_backlog_is_not_live_protocol_time_and_fair_polling(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / 'a.log', Path(tmp) / 'b.log'
            a.write_bytes(b'x\n' * 10000)
            b.write_text('[ORDER_ROUND_DONE] tc=261 round=0 errors=0\n')
            p = Progress(0)
            reader = LogReader(lambda: [a, b], p, byte_budget=128)
            reader.scan()
            self.assertEqual(p.business, 1)
            self.assertFalse(reader.caught_up)
            self.assertLess(reader.offsets[str(a)], a.stat().st_size)
            self.assertIsNone(p.check(1000, 2000, live=False))
            self.assertIn('FAIL_LIVENESS_STALL', p.check(1000, 2000))

    def test_ordinary_return_does_not_erase_clear_child(self):
        p = Progress(0)
        identity = 'session=1 node=0 cpu=0 contextGeneration=1 orderSeq=1'
        p.consume('cpu', '[ORDER-CPU] phase=INVOKE ' + identity, 1)
        p.consume('ep', '[ORDER-OBLIGATION] phase=REGISTER childId=clear kind=clear tick=1 ' + identity, 2)
        p.consume('cpu', '[ORDER-CPU] phase=RETURN ' + identity, 3)
        self.assertFalse(p.pending)
        self.assertTrue(p.transactions)
        self.assertIn('live CPU/requester/Home', p.finish())
        p.consume('ep', '[ORDER-OBLIGATION] phase=COMPLETE childId=clear kind=clear proof=ClearAck tick=4 ' + identity, 4)
        self.assertFalse(p.transactions)

    def test_transport_send_is_not_transaction_completion(self):
        p = Progress(0)
        p.consume('ep', '[ORDER-OBLIGATION] session=1 node=0 cpu=0 contextGeneration=1 orderSeq=1 phase=COMPLETE proof=SendSucceeded', 1)
        self.assertIn('terminal ACK proof', p.check(1, 1000))

    def test_tc254_only_checker_confirmed_complete_round_advances(self):
        p = Progress(0, expected=dict(nodes=2, sockets=1, tc=254, monitor='token'))
        p.consume('cpu', '[ATOMIC-CPU] phase=RETURN node=0 cpu=0 invocation=1 op=4 success=1', 1)
        p.consume('guest', '[ORDER_ROUND_DONE] tc=254 round=0 errors=0 verified=1', 2)
        self.assertEqual(p.business, 0)
        from test_memory_order_verify import monitor_trace, record
        p.expected_config['variant'] = 'drain'
        trace = monitor_trace()
        for e in trace.get('MONITOR-LIFECYCLE'):
            p.consume('cpu', record('MONITOR-LIFECYCLE', **e), 3)
        p.consume('guest', record('ORDER-MONITOR', **trace.get('ORDER-MONITOR')[0]), 4)
        self.assertEqual(p.business, 1)  # earlier done is reconsidered after causal evidence arrives
        p.consume('checker', '[ORDER_ROUND_DONE] tc=254 session=1 round=0 errors=0 verified=1', 7)
        # A duplicate with session metadata must not create new verified work.
        self.assertEqual(p.business, 1)

    def test_tc254_migration_progress_requires_post_drain_physical_transfer(self):
        from test_memory_order_verify import migration_trace, record
        for early_transfer in (False, True):
            p = Progress(0, expected=dict(nodes=2, sockets=2, tc=254, monitor='token', variant='migration'))
            trace = migration_trace()
            if early_transfer:
                next(e for e in trace.get('MONITOR-LIFECYCLE') if e['phase'] == 'MIGRATION').update(tick='2', eventSeq='2')
            for e in trace.get('MONITOR-LIFECYCLE'):
                p.consume('cpu', record('MONITOR-LIFECYCLE', **e), 1)
            p.consume('guest', record('ORDER-MONITOR', **trace.get('ORDER-MONITOR')[0]), 2)
            p.consume('guest', '[ORDER_ROUND_DONE] tc=254 round=0 stage=main errors=0 verified=1', 3)
            self.assertEqual(p.business, 0 if early_transfer else 1)

    def snapshots(self, p, omit=None, override=None):
        for node in (0, 1):
            for role, tag in [('home', 'HOME-STATE'), ('ep', 'EP-STATE'), ('cpu', 'CPU-STATE'), ('node', 'NODE-STATE')]:
                if (role, node) == omit:
                    continue
                values = dict.fromkeys(REQUIRED_COUNTERS[role], '0')
                values.update(node=str(node), final='1')
                if role == 'home':
                    values.update(home=str(node), socket='0')
                if role == 'ep':
                    values['socket'] = '0'
                if role == 'cpu':
                    values['cpu'] = '0'
                if override and override[:2] == (role, node):
                    values[override[2]] = override[3]
                p.consume('state', '[' + tag + '] ' + ' '.join(k + '=' + v for k, v in values.items()), 1)
                if role == 'cpu':
                    for cpu in (1, 2, 3):
                        extra = dict(values, cpu=str(cpu))
                        p.consume('state', '[' + tag + '] ' + ' '.join(k + '=' + v for k, v in extra.items()), 1)

    def configured(self):
        return Progress(0, expected=dict(nodes=2, sockets=1, cpus_per_node=4,
                                        homes=['0', '1'], strict=True))

    def test_exit_requires_every_home_node_socket_cpu(self):
        p = self.configured()
        self.snapshots(p)
        self.assertIsNone(p.finish())
        for role in ('home', 'ep', 'cpu', 'node'):
            p = self.configured()
            self.snapshots(p, omit=(role, 1))
            self.assertIn('missing endpoint', p.finish())
            self.assertTrue(p.snapshot('FAIL')['missing_endpoints'][role])

    def test_old_three_residuals_are_terminal_negative(self):
        for role, field in [('ep', 'pending_grants'), ('home', 'pending_clear'), ('home', 'pending_install')]:
            p = self.configured()
            self.snapshots(p, override=(role, 1, field, '1'))
            self.assertIn(field, p.finish())

    def test_final_snapshot_must_include_zero_live_gauges(self):
        p = self.configured()
        p.consume('home', '[HOME-STATE] home=0 final=1 outstanding=0', 1)
        self.assertIn('incomplete final home gauges', p.finish())

    def test_periodic_snapshot_does_not_replace_final(self):
        p = self.configured()
        self.snapshots(p, override=('ep', 1, 'final', '0'))
        self.assertIn('missing endpoint', p.finish())

    def test_no_explicit_topology_cannot_pass_on_one_seen_home(self):
        p = Progress(0)
        p.consume('home', '[UBCC-STATE] outstanding=0 pending_requesters=0', 1)
        self.assertIn('missing explicit expected endpoint', p.finish())

    def test_manifest_cannot_reduce_endpoint_set_to_seen_subset(self):
        p = Progress(0, expected=dict(nodes=2, sockets=1, cpus=['0:0', '1:0'], strict=True))
        self.assertIn('omits configured CPU', p.finish())

    def test_home_native_stage_gauges_normalize_flat_home_identity(self):
        p = self.configured()
        self.snapshots(p, omit=('home', 1))
        values = dict.fromkeys(HOME_NATIVE_LIVE, '0')
        values.update(dict.fromkeys(('outstanding', 'pending_requesters', 'resident_waiters', 'tombstones',
            'atomic_active', 'atomic_waiters', 'atomic_replay_inflight', 'atomic_replay_done',
            'atomic_revokes_pending', 'atomic_tokens', 'atomic_turns', 'atomic_continuation_credits',
            'waiting_clear', 'waiting_upgrade', 'write_reservations', 'persistence_waiters'), '0'))
        values.update(node='1', socket='0', home='1:0', controller='ubcc', final='1')
        p.consume('home', '[HOME-STATE] ' + ' '.join(k + '=' + v for k, v in values.items()), 1)
        self.assertIsNone(p.finish())
        values['clear_pending'] = '1'
        p.consume('home', '[HOME-STATE] ' + ' '.join(k + '=' + v for k, v in values.items()), 2)
        self.assertIn('clear_pending', p.finish())

    def test_legacy_home_snapshot_uses_each_real_socket_path(self):
        p = Progress(0, expected=dict(nodes=2, sockets=2, cpus=[]))
        for node in range(2):
            for socket in range(2):
                p.consume('/logs/ubio_tc246_n%d_s%d/stdout.log' % (node, socket), '[UBCC-STATE] outstanding=0', 1)
        self.assertFalse(p.missing_endpoints()['home'])
        self.assertEqual(len([k for k in p.endpoint_states if k[0] == 'home']), 4)
