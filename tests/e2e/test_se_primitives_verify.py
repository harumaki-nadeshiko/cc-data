import os
import unittest
from unittest.mock import patch
from se_primitives_verify import verify_llsc, verify_interference, configured_rounds


class LLScVerifierTest(unittest.TestCase):
    def setUp(self):
        env=patch.dict(os.environ, {'EP_SE_TEST_ROUNDS':'3'}, clear=True)
        env.start(); self.addCleanup(env.stop)

    def logs(self, tc=249, mode='legacy'):
        invalid=tc in (250,251,252,255)
        contract=('legacy-cache-invalidation' if invalid else 'legacy-exclusive') if mode=='legacy' else (
            'token-cancel-safety' if invalid else 'token-pair')
        nodes=range(8) if tc==255 else range(2)
        result=[f'[LLSC-LAUNCH] tc={tc} llsc_mode={mode} contract={contract} rounds=3 se_primitives=1',
                f'[LLSC-MODE] tc={tc} llsc_mode={mode} rounds=3']
        result += [f'[E2E_META] node={n} test=TC{tc}' for n in nodes]
        result += [f'[PHASE] node={n} phase=done status=done' for n in nodes]
        result += [f'[SE-RESULT] tc={tc} node={n} rounds=3 successes={0 if invalid else 3} errors=0'
                   for n in (nodes if tc in (251,252,255) else [0])]
        if invalid:
            result += ['[SE-LLSC-EVIDENCE] cpu=0 pa=0x18040000 pairs=3 invalidated=3 failed=3 '
                       'final=1 seq_cpu=1 context=0 mode=legacy']
        else:
            result += [f'[SE-COLD] tc={tc} node=0 attempt=1 old=0 status=0 stored_original=0 '
                       'readback=deferred first_round=no_target_access',
                       f'[SE-FIRST] tc={tc} round=1 old=0 status=0',
                       f'[SE-FINAL] tc={tc} value=3']
            for i in range(1,5):
                common=f'node=0 socket=0 seq_cpu=1 context=0 generation=1 line=0x18040000 mode={mode} pair_id={i}'
                result += [f'[LLSC-CAUSE] {common} event=ll_return event_seq={i*2} cause=legacy_cache',
                           f'[LLSC-CAUSE] {common} event=sc_return event_seq={i*2+1} success=1']
        return result

    def test_cold_and_formal_rounds(self):
        for tc in (249,253):
            good=self.logs(tc)
            self.assertTrue(verify_llsc(tc,good)[0])
            for bad in ([s for s in good if '[SE-COLD]' not in s], good+[s for s in good if '[SE-COLD]' in s][0:1],
                        [s.replace('attempt=1','attempt=2') for s in good],
                        [s.replace('event_seq=9 success=1','event_seq=9 success=0') for s in good]):
                self.assertFalse(verify_llsc(tc,bad)[0])

    def test_cancelled_probe_requires_failed_sc_and_snoop(self):
        good=self.logs(249,'token')
        good=[s.replace('event_seq=2 cause=legacy_cache','event_seq=2 cause=cancelled_ll').replace(
            'event_seq=3 success=1','event_seq=3 success=0') for s in good]
        good=[s.replace('old=0 status=0','old=0 status=1') if '[SE-COLD]' in s else s for s in good]
        self.assertFalse(verify_llsc(249,good)[0])
        good += ['[LLSC-CANCEL] origin=snoop reserve_pending=1']
        self.assertTrue(verify_llsc(249,good)[0])
        self.assertFalse(verify_llsc(249,[s.replace('status=1','status=0') for s in good])[0])

    def test_first_round_contract_and_final_value(self):
        good = self.logs(249, 'token')
        for marker in ('[SE-FIRST]', '[SE-FINAL]'):
            self.assertFalse(verify_llsc(249, [s for s in good if marker not in s])[0])
        for old, new in (('readback=deferred', 'readback=target'),
                         ('first_round=no_target_access', 'first_round=retry'),
                         ('round=1 old=0', 'round=1 old=1'), ('value=3', 'value=2')):
            self.assertFalse(verify_llsc(249, [s.replace(old, new) for s in good])[0])

    def test_real_cancel_in_first_formal_pair_is_not_warmup(self):
        # A deliberately reinstalled same-line copy causes a genuine cancel.
        # It must fail SC, and must never pass the all-formal-pairs contract.
        bad = [s.replace('event_seq=4 cause=legacy_cache', 'event_seq=4 cause=cancelled_ll')
               .replace('event_seq=5 success=1', 'event_seq=5 success=0')
               for s in self.logs(249, 'token')]
        bad += ['[LLSC-CANCEL] origin=snoop reserve_pending=1']
        self.assertFalse(verify_llsc(249, bad)[0])

    def test_causal_threshold_and_identity(self):
        for tc in (250,251,252,255):
            verify=verify_llsc if tc==250 else verify_interference
            good=self.logs(tc)
            self.assertTrue(verify(tc,good)[0])
            for bad in ([s for s in good if '[SE-LLSC-EVIDENCE]' not in s],
                        [s.replace('pairs=3','pairs=2') for s in good],
                        [s.replace('invalidated=3','invalidated=2') for s in good],
                        [s.replace('context=0','context=1') for s in good],
                        [s.replace('final=1','final=0') for s in good],
                        [s.replace('errors=0','errors=1') for s in good]):
                self.assertFalse(verify(tc,bad)[0])
            bad=good+[s.replace('pairs=3','pairs=2') for s in good if 'SE-LLSC-EVIDENCE' in s]
            self.assertFalse(verify(tc,bad)[0])

    def test_mode_manifest_is_mandatory(self):
        good=self.logs(250)
        for bad in ([s for s in good if 'LLSC-LAUNCH' not in s],
                    [s.replace('llsc_mode=legacy','llsc_mode=token') for s in good],
                    [s.replace('contract=legacy-cache-invalidation','contract=token-cancel-safety') for s in good]):
            self.assertFalse(verify_llsc(250,bad)[0])

    def test_token_owner_only_does_not_pass_legacy_causality(self):
        good=[s for s in self.logs(250,'token') if 'SE-LLSC-EVIDENCE' not in s]
        self.assertFalse(verify_llsc(250,good)[0])
        for i in range(1,4):
            key=f'node=0 socket=0 seq_cpu=1 context=0 generation=1 line=0x18040000 mode=token pair_id={i}'
            good += [f'[LLSC-CAUSE] {key} event=ll_return event_seq={2*i} cause=cancelled_ll',
                     f'[LLSC-CAUSE] {key} event=sc_local_reject event_seq={2*i+1} success=0']
        good+=['[LLSC-SUMMARY] context=0 line=0x18040000 mode=token ll_returns=3 owner_releases=3 '
               'll_cancelled=3 pairs=0 invalidated=0 causal_pairs=0']
        self.assertTrue(verify_llsc(250,good)[0])
        self.assertFalse(verify_llsc(250,[s.replace('causal_pairs=0','causal_pairs=3') for s in good])[0])

    def test_configured_rounds(self):
        for value in ('','0','-1','01','abc','1000001'):
            with patch.dict(os.environ,{'EP_SE_TEST_ROUNDS':value}):
                with self.assertRaises(ValueError): configured_rounds(250)


if __name__=='__main__': unittest.main()
