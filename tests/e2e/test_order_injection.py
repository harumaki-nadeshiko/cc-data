"""Exercise the actual Home injection code, not a separately invented model."""
import pathlib
import subprocess
import tempfile
import unittest
from test_memory_order_verify import litmus_fixture, record
from memory_order_verify import verify


class InjectionTests(unittest.TestCase):
    def test_rejected_or_expired_round_never_passes(self):
        for phase in ('REJECTED', 'EXPIRED'):
            _, lines = litmus_fixture(256, (0, 0))
            lines.append(record('ORDER-INJECT', phase=phase, round=0))
            self.assertIn('perturbation not armed', verify(256, iter(lines), require_model=False)[1])

    def test_after_return_expiry_is_not_premature_not_armed(self):
        from protocol_watchdog import Progress
        _, lines = litmus_fixture(256, (0, 0))
        lines.append(record('ORDER-INJECT', phase='EXPIRED', round=0, afterReturn=1,
                            reason='armed-not-triggered'))
        self.assertNotIn('perturbation not armed',
                         verify(256, iter(lines), require_model=False)[1])
        late, early = Progress(0), Progress(0)
        late.consume('ubio', lines[-1], 1)
        self.assertIsNone(late.failure)
        early.consume('ubio', record('ORDER-INJECT', phase='EXPIRED', round=0), 1)
        self.assertIn('FAIL_INJECTION_NOT_ARMED', early.failure)

    def test_expiry_waits_for_next_round_after_return(self):
        source = (pathlib.Path(__file__).resolve().parents[2] /
                  'modules/ubiomodule/ubio_main.cc').read_text()
        close = source[source.index('if (b.reserved[0] == 1 && b.fence.id == UINT64_MAX)')::]
        body = close[:close.index('auto previous = g_orderInjectionRetired.find(key);')]
        self.assertIn('i.closed = true;', body)
        self.assertNotIn('phase=EXPIRED', body)
        arm = source[source.index('auto previous = g_orderInjectionRetired.find(key);')::]
        arm = arm[:arm.index('const bool valid =')]
        self.assertIn('phase=EXPIRED', arm)
        self.assertIn('i->round >= b.fence.cut', arm)

    def test_actual_home_reject_idempotency_fresh_reqid_match_and_expiry(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        if not pathlib.Path('/.dockerenv').exists(): self.fail('Docker required')
        source = (root / 'modules/ubiomodule/ubio_main.cc').read_text()
        implementation = source[source.index('struct OrderInjection {'):source.index('// ── Delayed message queue')]
        program = r'''
#include "protocol/CoherenceMessage.hh"
#include "protocol/TestOnlyOrderDelivery.hh"
#include <deque>
#include <map>
#include <cassert>
using namespace cc::glob;
template<class... T> void LogInfo(T&&...) {}
''' + implementation + r'''
int main() {
    CoherenceMessage req, response;
    req.h.flags = CFLAG_ORDER_INJECT; req.h.reqId = 1;
    req.b.outerFenceReq = UBOuterFenceReqBody{};
    auto &b = req.b.outerFenceReq;
    b.fence.stream = {42, 0, 0, 10}; b.fence.cut = 0;
    b.acceptedCount = 2; b.retireThrough = (2ULL << 32) | 1;
    armOrderInjection(req, 0, 0, 1, response);
    assert(response.b.outerFenceResp.accepted && g_orderInjections.size() == 1);
    armOrderInjection(req, 0, 0, 2, response); // retry idempotent
    assert(response.b.outerFenceResp.accepted && g_orderInjections.size() == 1);
    req.h.reqId = 2; armOrderInjection(req, 0, 0, 3, response); // fresh reqId
    assert(response.b.outerFenceResp.accepted && g_orderInjections.size() == 1);
    cc::order::Stamp stamp; stamp.stream = b.fence.stream; stamp.seq = 1;
    cc::order::setInjectionEpoch(stamp, b.retireThrough);
    assert(matchesOrderInjection(g_orderInjections.front(), stamp, 0x10200000));
    assert(!matchesOrderInjection(g_orderInjections.front(), stamp, 0x10204000));
    stamp.stream.generation = 9; assert(!matchesOrderInjection(g_orderInjections.front(), stamp));
    stamp.stream.generation = 11; assert(matchesOrderInjection(g_orderInjections.front(), stamp));
    stamp.stream.session = 43; assert(!matchesOrderInjection(g_orderInjections.front(), stamp));
    stamp.stream.session = 42;
    stamp.stream.context = 1; assert(!matchesOrderInjection(g_orderInjections.front(), stamp));
    stamp.stream.context = 0;
    stamp.stream.cpu = 1; assert(!matchesOrderInjection(g_orderInjections.front(), stamp));
    stamp.stream.cpu = 0; cc::order::setInjectionEpoch(stamp, b.retireThrough + 1);
    assert(!matchesOrderInjection(g_orderInjections.front(), stamp));
    // A new round without RETURN close cannot expire or unblock the old round.
    auto next = req; next.h.reqId = 3; next.b.outerFenceReq.fence.cut = 1;
    next.b.outerFenceReq.retireThrough++;
    armOrderInjection(next, 0, 0, 1000000, response);
    assert(!response.b.outerFenceResp.accepted && g_orderInjections.size() == 1);
    armOrderInjection(next, 0, 0, 1000001, response);
    assert(!response.b.outerFenceResp.accepted && g_orderInjections.size() == 1);
     // A close without a completed round receipt cannot expire an armed entry.
     b.fence.id = UINT64_MAX; b.reserved[0] = 1;
     armOrderInjection(req, 0, 0, 1000002, response);
     assert(!response.b.outerFenceResp.accepted && g_orderInjections.size() == 1);
     b.reserved[1] = 1;
     b.fence.cut = 99; // another round's RETURN cannot expire this round
     armOrderInjection(req, 0, 0, 1000002, response);
     assert(!response.b.outerFenceResp.accepted && g_orderInjections.size() == 1);
     b.fence.cut = 0;
    armOrderInjection(req, 0, 0, 1000002, response);
    // RETURN close only marks the round; it must not kill a target that can
    // still arrive before the next round starts.
    assert(response.b.outerFenceResp.accepted && g_orderInjections.size() == 1);
    assert(g_orderInjections.front().closed);
    // Rejected identity remains rejected. A genuinely fresh request may retry
    // that next round only after close; no rejected reqId can become accepted.
    next.h.reqId = 4; armOrderInjection(next, 0, 0, 1000003, response);
     assert(response.b.outerFenceResp.accepted && g_orderInjections.size() == 1);
     assert(g_orderInjections.front().round == 1 && !g_orderInjections.front().closed);
     // An unarmed epoch RETURN is not an expiry and cannot close a live epoch.
     auto unarmed = req; unarmed.b.outerFenceReq.retireThrough += 100;
     armOrderInjection(unarmed, 0, 0, 1000004, response);
     assert(!response.b.outerFenceResp.accepted && g_orderInjections.size() == 1);
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            cpp, binary = pathlib.Path(tmp) / 'injection.cc', pathlib.Path(tmp) / 'injection'
            cpp.write_text(program)
            subprocess.run(['g++', '-std=c++17', '-O0', '-I' + str(root), str(cpp), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True)

    def test_test_only_handshake_determinism_and_disabled_gate(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        if not pathlib.Path('/.dockerenv').exists(): self.fail('Docker required')
        program = r'''
#include "protocol/TestOnlyOrderDelivery.hh"
#include <cassert>
int main() {
    using namespace cc::testonly;
    setenv("EP_SE_PRIMITIVES", "0", 1);
    assert(!enabled());
    assert(!mapDelivery("/tmp", 42, 2)); // absent, not a silent success
    unsetenv("EP_SE_PRIMITIVES"); assert(!enabled());
    setenv("EP_SE_PRIMITIVES", "1", 1); assert(enabled());
    Delivery d; d.epoch=5; d.observerStart=100;
    uint64_t start=0;
    assert(!ready(d, 5, 7, 3, 10, start, 999)); assert(!start);
    d.open=1; d.generation=7; d.cut=3;
    assert(!ready(d, 6, 7, 3, 10, start, 999)); assert(!start);
    assert(!ready(d, 5, 8, 3, 10, start, 999)); assert(!start);
    assert(!ready(d, 5, 7, 4, 10, start, 999)); assert(!start);
    assert(!ready(d, 5, 7, 3, 10, start, 100)); assert(start==10);
    assert(!ready(d, 5, 7, 3, 10+DeliveryDelay-1, start, 101));
    assert(!ready(d, 5, 7, 3, 10+DeliveryDelay, start, 100));
    assert(ready(d, 5, 7, 3, 10+DeliveryDelay, start, 101));
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            cpp, binary = pathlib.Path(tmp) / 'delivery.cc', pathlib.Path(tmp) / 'delivery'
            cpp.write_text(program)
            subprocess.run(['g++', '-std=c++17', '-O0', '-I' + str(root), str(cpp), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True)
        svc = (root / 'gem5/src/arch/arm/linux/se_workload.cc').read_text()
        self.assertIn('operation == 8 && !cc::testonly::enabled()', svc)
        backend = (root / 'gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc').read_text()
        body = backend[backend.index('EPBackend::armTestOnlyOrderDelivery'):]
        self.assertLess(body.index('if (!cc::testonly::enabled()) return -95;'),
                        body.index('_testDelivery = cc::testonly::mapDelivery'))
        workload = (root / 'tests/e2e/workloads/e2e_memory_order_common.h').read_text()
        negative = workload[workload.index('ocontrol(8, g,'):]
        self.assertIn('TEST_ONLY_PRIMITIVE_REJECTED', negative)
        self.assertIn('oemit(); ++oerrors;', negative)
        self.assertIn('_exit_program(oerrors ? 1 : 0)', negative)

    def test_tc260_verifier_checks_remain_hard_failures(self):
        from test_memory_order_verify import fence_trace
        from memory_order_verify import check_fence_history
        for mutation in ('observer', 'injection', 'cut', 'atomic-name', 'dsb-retire'):
            t = fence_trace()
            if mutation == 'observer':
                next(e for e in t.get('ORDER-FENCE') if e['phase'] == 'RETURN')['unrelatedProgress'] = '0'
            elif mutation == 'injection':
                for e in t.get('ORDER-OBLIGATION'): e.update(injected='0', delayTicks='0')
            elif mutation == 'cut':
                next(e for e in t.get('ORDER-FENCE') if e['phase'] == 'SNAPSHOT')['accesses'] = '1:0:0:1:1'
            elif mutation == 'atomic-name':
                for e in t.get('ORDER-OBLIGATION'):
                    if e['kind'] == 'invalidate': e.update(kind='atomic', proof='AtomicResultAck')
            else:
                t.records['ORDER-FENCE'] = [e for e in t.get('ORDER-FENCE') if e['phase'] != 'REGISTER_RETIRE']
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                check_fence_history(t)

    def test_ha_clear_receipt_exact_identity_and_gate(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        if not pathlib.Path('/.dockerenv').exists(): self.fail('Docker required')
        program = r'''
#include "protocol/TestOnlyOrderFaults.hh"
#include <cassert>
int main() {
    using namespace cc::glob;
    using namespace cc::testonly;
    CoherenceMessage ack;
    ack.h.type=CoherenceMessageType::HAPermissionAck;
    ack.h.srcNode=1; ack.h.srcSocket=1; ack.h.dstNode=0; ack.h.dstSocket=1;
    ack.h.reqId=31; ack.h.homeLinePa=0x280000;
    ack.h.order.stream={42,2,2,7}; ack.h.order.seq=9;
    ack.b.haPermissionAck.permissionEpoch=19;
    cc::order::setInjectionEpoch(ack.h.order, (0x121ULL<<32)|1);
    setenv("EP_SE_PRIMITIVES", "0", 1); assert(!haClearStamp(ack.h.order));
    setenv("EP_SE_PRIMITIVES", "1", 1); assert(haClearStamp(ack.h.order));
    const auto q=haClearRequest(ack);
    assert(completeQueueClearIdentity(q));
    assert(q.h.epoch==19 && q.h.homeNode==0 && q.h.homeSocket==1);
    auto r=q; r.h.type=CoherenceMessageType::ClearResp;
    r.h.srcNode=0; r.h.srcSocket=1; r.h.dstNode=1; r.h.dstSocket=1;
    r.b.clearResp.accepted=true;
    assert(clearResponseMatches(q,r));
    for (unsigned mutation=0; mutation<7; ++mutation) {
        auto wrong=q;
        switch(mutation) {
          case 0: ++wrong.h.reqId; break;
          case 1: ++wrong.h.epoch; break;
          case 2: ++wrong.h.homeLinePa; break;
          case 3: ++wrong.h.srcSocket; break;
          case 4: ++wrong.h.order.stream.session; break;
          case 5: ++wrong.h.order.stream.generation; break;
          case 6: ++wrong.h.order.seq; break;
        }
        assert(!sameClearRequest(q,wrong));
        assert(!clearResponseMatches(wrong,r));
    }
    cc::order::setInjectionEpoch(ack.h.order,0); assert(!haClearStamp(ack.h.order));
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            cpp, binary = pathlib.Path(tmp) / 'ha-clear.cc', pathlib.Path(tmp) / 'ha-clear'
            cpp.write_text(program)
            subprocess.run(['g++', '-std=c++17', '-O0', '-I' + str(root), str(cpp), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True)

    def test_adapter_retires_rejection_before_failure_callback(self):
        root = pathlib.Path(__file__).resolve().parents[2]
        source = (root / 'gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc').read_text()
        body = source[source.index('if (coh->h.type == CoherenceMessageType::OuterFenceResp)'):]
        self.assertLess(body.index('_fenceWireIds.erase'), body.index('if (failed) failed()'))
        self.assertLess(body.index('_fenceRetries.erase'), body.index('if (failed) failed()'))
        self.assertNotIn('if (!coh->b.outerFenceResp.accepted) return;', body)

    def test_close_is_bound_to_measured_round_return_and_epoch(self):
        source = (pathlib.Path(__file__).resolve().parents[2] /
                  'gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc').read_text()
        close = source[source.index('// Close only after the architectural RETURN'):]
        self.assertIn('receipt.injectionEpoch == _injectionEpoch', close)
        self.assertIn('receipt.round == _orderInjectionRound', close)
        self.assertIn('receipt.measurement == "completion"', close)
        self.assertIn('f.stream == _injectionStream', close)
        self.assertLess(source.index('[ORDER-FENCE] phase=RETURN'),
                        source.index('// Close only after the architectural RETURN'))
