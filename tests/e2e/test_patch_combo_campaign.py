import importlib.util
from pathlib import Path
import sys
import unittest

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'scripts'))
import run_patch_combo_campaign as campaign
import run_se_atomic_matrix as matrix

class ComboTests(unittest.TestCase):
    def test_build_graph(self):
        self.assertEqual(campaign.BUILD['C3'], campaign.BUILD['C34'])
        self.assertEqual(campaign.BUILD['C123'], campaign.BUILD['C1234'])
        for patch, pairs in {'p1':[('C0','C1')], 'p2':[('C1','C12')],
             'p3':[('C0','C3'),('C12','C123')],
             'p4':[('C3','C34'),('C123','C1234')]}.items():
            for a,b in pairs:
                self.assertEqual(set(campaign.PATCHES[a]) ^ set(campaign.PATCHES[b]), {patch})

    def test_explicit_historical_mapping(self):
        for tc in (249,253):
            for old,mode,contract,new in [('lse','legacy','legacy-exclusive','llsc-legacy'),
                                           ('llsc','token','token-pair','llsc-token')]:
                row=matrix.item_contract(dict(tc=tc,entry=old))
                self.assertEqual((row['llsc_mode'],row['contract'],row['entry'],row['historical_entry']),
                                 (mode,contract,new,old))
                with self.assertRaises(ValueError):
                    matrix.item_contract(dict(tc=tc,entry=old,
                                         llsc_mode='legacy' if mode=='token' else 'token'))

if __name__=='__main__': unittest.main()
