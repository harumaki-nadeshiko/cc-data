"""Regression contract for removal of the intrusive CPU drain layer."""
from pathlib import Path
import sys
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import run_pristine_o3_ubcc as runner
from memory_order_verify import check_o3_pairs
from test_memory_order_verify import EvidenceTrace
from test_e2e import memory_order_config


class PristineO3Tests(unittest.TestCase):
    def test_exact_ubcc_only_matrix(self):
        items = runner.items()
        self.assertEqual(len(items), 64)
        self.assertEqual({i['arm'] for i in items}, {'vanilla', 'optimized'})
        self.assertEqual(len([i for i in items if i['tc'] == 254]), 12)
        self.assertEqual(len([i for i in items if i['tc'] == 264]), 12)
        for i in items:
            self.assertEqual(i['slots'], {'2n1s': 5, '8n1s': 17, '2n2s': 7}[i['topo']])
            self.assertEqual((i['watchdog_sample_sec'], i['watchdog_stall_sec']), (5, 120))
            self.assertEqual(i['rounds'], 10 if i['tc'] in (254, 264) else 100)

    def test_lifecycle_variants_accepted(self):
        for variant in ('context', 'migration', 'drain', 'pending-ll'):
            with mock.patch.dict('os.environ', {'EP_ORDER_VARIANT': variant}, clear=True):
                self.assertEqual(memory_order_config(254, 2, 1)['variant'], variant)
        with mock.patch.dict('os.environ', {}, clear=True):
            self.assertEqual(memory_order_config(254, 2, 1)['variant'], 'context')

    def test_cpu_and_runner_lifecycle_symbols(self):
        expected = {
            'gem5/src/cpu/base.cc': ('phase1Suspend', 'phase1Activate', 'phase1Drain',
                                     'phase1Migrate'),
            'gem5/src/cpu/base.hh': ('phase1Suspend', 'phase1Activate', 'phase1Drain',
                                     'phase1Migrate'),
            'gem5/src/cpu/BaseCPU.py': ('phase1Suspend', 'phase1Activate',
                                        'phase1Drain', 'phase1Migrate'),
            'tests/e2e/test_e2e.py': ('_resume_drained', 'm5.drain('),
        }
        for name, symbols in expected.items():
            text = (ROOT / name).read_text()
            for symbol in symbols:
                self.assertIn(symbol, text)

    def test_pair_evidence_is_required_and_failed_sc_rejected(self):
        t = EvidenceTrace(254, 'llsc-pair')
        t.records['ORDER-MONITOR'] = [dict(round='0', status='0', fresh_status='0',
            old='0', value='0', fresh_old='0', fresh_value='1', errors='0')]
        t.records['ORDER-MONITOR-B'] = [dict(round='0', status='0', old='0', value='1', errors='0')]
        t.records['ORDER-COLD'] = [dict(status='0')]
        with self.assertRaises(ValueError):
            check_o3_pairs(t)
        for pair in range(3):
            for event, seq in (('ll_return', 2 * pair), ('sc_return', 2 * pair + 1)):
                t.records['LLSC-CAUSE'].append(dict(node='0', context='0', seq_cpu='0',
                    generation='0', line='0x40000', pair_id=str(pair), event=event,
                    event_seq=str(seq), success='1'))
        check_o3_pairs(t)
        t.records['LLSC-CAUSE'].append(dict(t.records['LLSC-CAUSE'][0], pair_id='100', event_seq='100'))
        check_o3_pairs(t)  # an LL without an SC is not another committed pair
        t.records['LLSC-CAUSE'][-1]['success'] = '0'
        t.records['LLSC-CAUSE'][-2]['success'] = '0'
        with self.assertRaises(ValueError):
            check_o3_pairs(t)


if __name__ == '__main__':
    unittest.main()
