"""Independent directed topology/scope gate; not a claim of herd scope support."""
import importlib.util
from pathlib import Path
import unittest

PATH = Path(__file__).resolve().parents[1] / 'tests/e2e/litmus/scope_reference.py'
SPEC = importlib.util.spec_from_file_location('phase1_scope_reference', PATH)
scope = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scope)


class ScopeReferenceTest(unittest.TestCase):
    def test_split_inner_domain_does_not_cover_cross_node_cycle(self):
        for roles in ((0, 1), (0, 1, 0, 1), (0, 1, 2, 3)):
            for variant in ('dmb-ish', 'dsb-ish'):
                self.assertFalse(scope.full_cycle_covered(variant, 'split-ISH', roles))

    def test_two_sockets_in_one_node_share_inner_domain(self):
        # Local socket identity does not partition the configured node ISH.
        for variant in ('dmb-ish', 'dsb-ish'):
            self.assertTrue(scope.full_cycle_covered(variant, 'split-ISH', (0, 0, 0, 0)))

    def test_location_endpoints_are_part_of_the_inner_scope(self):
        for variant in ('dmb-ish', 'dsb-ish'):
            self.assertFalse(scope.full_cycle_covered(variant, 'split-ISH', (0, 0), (0, 1)))
            self.assertFalse(scope.full_cycle_covered(variant, 'split-ISH', (0, 0), (1, 1)))
            self.assertTrue(scope.full_cycle_covered(variant, 'split-ISH', (0, 0), (0, 0)))
            self.assertTrue(scope.full_cycle_covered(variant, 'wide-ISH', (0, 0), (0, 1)))
        for variant in ('ar', 'dmb-osh', 'dsb-osh', 'dmb-sy', 'dsb-sy'):
            self.assertTrue(scope.full_cycle_covered(variant, 'split-ISH', (0, 0), (0, 1)))
        with self.assertRaises(ValueError):
            scope.full_cycle_covered('dmb-ish', 'split-ISH', (0, 0), ())

    def test_wide_inner_outer_and_system_cover_cross_node_cycle(self):
        for roles in ((0, 1), (0, 1, 0, 1), (0, 1, 2, 3)):
            for variant in ('dmb-ish', 'dsb-ish'):
                self.assertTrue(scope.full_cycle_covered(variant, 'wide-ISH', roles))
            for domain in ('split-ISH', 'wide-ISH'):
                for variant in ('dmb-osh', 'dsb-osh', 'dmb-sy', 'dsb-sy', 'ar'):
                    self.assertTrue(scope.full_cycle_covered(variant, domain, roles))

    def test_relaxed_has_no_fence_edges_and_bad_mapping_is_rejected(self):
        for domain in ('split-ISH', 'wide-ISH'):
            self.assertFalse(scope.full_cycle_covered('relaxed', domain, (0, 1)))
        for variant, domain, roles in (('ish', 'split-ISH', (0, 1)),
                                        ('ar', 'implicit', (0, 1)), ('ar', 'split-ISH', ())):
            with self.assertRaises(ValueError):
                scope.full_cycle_covered(variant, domain, roles)


if __name__ == '__main__':
    unittest.main()
