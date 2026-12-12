#!/usr/bin/env python3
"""Docker-only pure lifecycle gate tests, including missing/debt negative cases."""
import importlib.util
from pathlib import Path
import unittest

path=Path(__file__).resolve().parents[1]/'configs/phase4/quiescence.py'
spec=importlib.util.spec_from_file_location('p4q',path)
q=importlib.util.module_from_spec(spec)
spec.loader.exec_module(q)


class Gates(unittest.TestCase):
    def home(self):
        keys=('outstanding pending_requesters resident_waiters tombstones waiting_clear waiting_upgrade '
            'write_reservations persistence_waiters atomic_active atomic_waiters atomic_revokes_pending '
            'atomic_replay_inflight pending_publication pending_fences ordinary_pending clear_pending '
            'permission_pending publication_pending atomic_result_ack_pending fence_pending fence_response_pending '
            'pending_responses delayed_messages pending_data_requests pending_fills pending_backstore_acks '
            'meta_pending meta_deferred').split()
        return dict(dict.fromkeys(keys,0),tick=100)

    def test_missing_fails(self):
        self.assertFalse(q.home_zero({}))
        self.assertFalse(q.cut_zero([],[],{},100,10))

    def test_all_zero(self):
        self.assertTrue(q.cut_zero([dict(target=100,pending=0,guest_drained=True)],
            [self.home()],dict(tick=100,pending=0),100,10))

    def test_endpoint_debt(self):
        self.assertFalse(q.cut_zero([dict(target=100,pending=2,guest_drained=True)],
            [self.home()],dict(tick=100,pending=0),100,10))

    def test_ha_actual_schema(self):
        keys=('outstanding pending_requesters resident_waiters tombstones install_pending persistence_pending '
            'atomic_active atomic_waiters atomic_revokes_pending atomic_replay_inflight pending_install '
            'pending_publication pending_fences ordinary_pending clear_pending permission_pending '
            'publication_pending atomic_result_ack_pending fence_pending fence_response_pending '
            'pending_responses delayed_messages pending_data_requests pending_ha_requests pending_ha_outputs').split()
        h=dict(dict.fromkeys(keys,0),home_kind=1,tick=100)
        self.assertTrue(q.home_zero(h))
        h['pending_ha_outputs']=1
        self.assertFalse(q.home_zero(h))
        del h['pending_ha_outputs']
        self.assertFalse(q.home_zero(h))

    def test_home_and_transport_debt(self):
        h=self.home(); h['pending_publication']=1
        self.assertFalse(q.home_zero(h))
        self.assertFalse(q.cut_zero([dict(target=100,pending=0,guest_drained=True)],
            [self.home()],dict(tick=100,pending=1),100,10))

    def test_stale_or_misaligned_receipt(self):
        self.assertFalse(q.cut_zero([dict(target=90,pending=0,guest_drained=True)],
            [self.home()],dict(tick=100,pending=0),100,10))
        h=self.home();h['tick']=1
        self.assertFalse(q.cut_zero([dict(target=100,pending=0,guest_drained=True)],
            [h],dict(tick=100,pending=0),100,10))

    def test_real_multiphase_drain_receipt(self):
        import sys
        import tempfile
        import json
        sys.path.insert(0,str(Path(__file__).parent))
        import phase4_baseline as baseline
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); node=root/'node0'; node.mkdir()
            (node/'drain.json').write_text(json.dumps(dict(global_drained=True,calls=2,p4_quiescence=True)))
            (node/'quiescence.json').write_text(json.dumps(dict(passed=True,drain_calls=2)))
            data=baseline.inspect_node(root,0,2,{}, {})
            self.assertTrue(data['checks']['global_drain'])
            (node/'quiescence.json').write_text(json.dumps(dict(passed=False,drain_calls=2)))
            self.assertFalse(baseline.inspect_node(root,0,2,{}, {})['checks']['global_drain'])


if __name__=='__main__':
    assert Path('/.dockerenv').exists()
    unittest.main()
