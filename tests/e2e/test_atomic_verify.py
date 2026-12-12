import unittest
from atomic_verify import check_history, check_replay, check_cpu, check_coverage, check_scenarios, check_turns


class AtomicVerifierTest(unittest.TestCase):
    def events(self):
        base = dict(_home="1:0", session="1", node="0", socket="0", reqId="1",
                    line="0x60000", offset="0", size="8", op="1", compare="0",
                    operand="1", old="0", new="1", success="1", didWrite="1",
                    predecessor="0", epoch="1", pendingMask="0", ownerReleased="1",
                    dataVisible="1")
        return [dict(base, phase=p, eventSeq=str(i)) for i, p in enumerate(
            ("ACCEPT", "DATA_READY", "EVALUATE", "PUBLISH_DONE", "COMMIT"), 1)]

    def test_valid_and_double_commit(self):
        self.assertEqual(len(check_replay(self.events())), 1)
        with self.assertRaises(ValueError):
            check_replay(self.events() + [self.events()[-1]])

    def test_replay_keeps_original_epoch_after_later_commit(self):
        original = self.events()
        later = [dict(e, reqId="2", predecessor="1", epoch="2", old="1", new="2",
                      eventSeq=str(int(e["eventSeq"]) + len(original)))
                 for e in self.events()]
        replay = dict(original[-1], phase="REPLAY", eventSeq="11")
        commits = check_replay(original + later + [replay])
        self.assertEqual(len(commits), 2)
        check_history(commits)
        for wrong_epoch in ("0", "2"):
            with self.assertRaisesRegex(ValueError, "replay result changed epoch"):
                check_replay(original + later + [dict(replay, epoch=wrong_epoch)])

    def test_missing_and_publish_order(self):
        events = self.events()
        for i in range(len(events)):
            with self.assertRaises(ValueError):
                check_replay(events[:i] + events[i + 1:])
        events[3]["eventSeq"] = "6"
        with self.assertRaises(ValueError):
            check_replay(events)

    def test_wrong_old_and_arithmetic(self):
        events = [self.events()[-1]]
        events[0]["new"] = "2"
        with self.assertRaises(ValueError):
            check_history(events)

    def test_cpu_duplicate_and_time(self):
        good = [dict(cpu="0", invocation="1", phase="INVOKE", tick="1"),
                dict(cpu="0", invocation="1", phase="RETURN", tick="2")]
        check_cpu(good)
        for bad in (good[:1], good + good[-1:], [good[0], dict(good[1], tick="0")]):
            with self.assertRaises(ValueError):
                check_cpu(bad)

    def test_sc_cannot_all_fail_as_success_control(self):
        e = self.events()[-1]
        e.update(op="4", success="0", didWrite="0", new="1")
        with self.assertRaises(ValueError):
            check_history([e])

    def test_replay_new_and_predecessor_are_bound(self):
        for field in ('new','predecessor'):
            events=self.events()
            replay=dict(events[-1],phase='REPLAY',eventSeq='6')
            replay[field]='99'
            with self.assertRaisesRegex(ValueError,'replay result changed'):
                check_replay(events+[replay])

    def test_missing_state_and_fault_coverage_fail_closed(self):
        for tc in (244,245,246,247,248):
            with self.assertRaises(ValueError):
                check_coverage(tc,[],[])

    def test_evaluate_before_revoke_is_rejected(self):
        for field in ('pendingMask','ownerReleased'):
            events=self.events()
            evaluate=next(e for e in events if e['phase']=='EVALUATE')
            evaluate[field]='1' if field=='pendingMask' else '0'
            with self.assertRaisesRegex(ValueError,'evaluated before'):
                check_replay(events)

    def test_aba_control_and_write_merge_cannot_be_empty(self):
        for tc in (244,245,246,247,248):
            with self.assertRaises(ValueError):
                check_scenarios(tc,[],[],1,8,1,[])

    def test_exact_protected_pair_and_fifo(self):
        base=dict(self.events()[0],tick='1',ticket='1',cpu='0',context='0',contextGeneration='1')
        ll=dict(base,phase='COMMIT',eventSeq='2',tick='2',op='3',token='7',epoch='5')
        sc=dict(base,phase='ACCEPT',eventSeq='3',tick='3',op='4',reqId='2',token='7',tokenEpoch='5')
        done=dict(sc,phase='COMMIT',eventSeq='4',tick='4',success='1')
        check_turns([ll,sc,done],[])
        with self.assertRaisesRegex(ValueError,'exact monitor'):
            check_turns([ll,sc,dict(done,contextGeneration='2')],[])
        with self.assertRaisesRegex(ValueError,'protected LL'):
            check_turns([ll,dict(sc,op='3')],[])
        with self.assertRaisesRegex(ValueError,'bypassed'):
            check_turns([dict(base,phase='QUEUED',eventSeq='1'),
                         dict(base,phase='ACCEPT',eventSeq='2',reqId='2',ticket='2')],[])

    def test_owner_release_exact_generation_and_replay_token(self):
        ll=dict(self.events()[0],phase='COMMIT',tick='1',op='3',token='7',epoch='5',ticket='1')
        control='[ATOMIC-REVOKE] phase=RESERVATION_REVOKE home=1:0 tick=2 line=0x60000 token=7 reason=owner'
        check_turns([ll],[control])
        for reason in ('write','permission','expiry'):
            with self.assertRaisesRegex(ValueError,'non-owner'):
                check_turns([ll],[control.replace('reason=owner','reason='+reason)])
        with self.assertRaisesRegex(ValueError,'undrained'):
            check_turns([ll],[control.replace('token=7','token=8')])
        events=[dict(e,token='7',tokenEpoch='5',turnGeneration='1') for e in self.events()]
        with self.assertRaisesRegex(ValueError,'changed token'):
            check_replay(events+[dict(events[-1],phase='REPLAY',eventSeq='6',token='8')])


if __name__ == "__main__":
    unittest.main()
