#include "protocol/AtomicLiveness.hh"
#include <cassert>
#include <iostream>
using namespace cc::glob;
int main() {
    for(unsigned owners:{8U,32U}) {
        AtomicLiveness fair;
        std::vector<CoherenceMessage> requests;
        for(unsigned n=0;n<owners;++n) {
            CoherenceMessage m; m.h.homeLinePa=64; m.h.srcNode=n/4; m.h.srcSocket=0;
            m.h.reqId=n+1; m.b.atomicReq.sessionId=101;
            m.b.atomicReq.op=AtomicOp::ReserveRead; m.b.atomicReq.monitor={n,n,1};
            requests.push_back(m);
            assert(fair.admit(64,atomicKey(m),m.b.atomicReq.monitor,true,true,10));
            const auto ticket=fair.find(64,atomicKey(m))->ticket;
            assert(fair.admit(64,atomicKey(m),m.b.atomicReq.monitor,true,true,99));
            assert(fair.find(64,atomicKey(m))->ticket==ticket);
        }
        for(unsigned n=0;n<owners;++n) {
            const auto &m=requests[n]; assert(fair.eligible(64,atomicKey(m)));
            auto p=fair.begin(64,100+n);
            ReservationToken token{n+1,7,64,atomicKey(m).stream,m.b.atomicReq.monitor,atomicKey(m),0};
            fair.protect(64,p,token,200+n);
            auto sc=m; sc.h.reqId+=100; sc.b.atomicReq.op=AtomicOp::StoreConditional;
            sc.b.atomicReq.reservationId=token.id; sc.b.atomicReq.reservationEpoch=token.epoch;
            assert(fair.continuation(sc));
            if(n+1<owners) assert(!fair.eligible(64,atomicKey(requests[n+1])));
            auto bad=sc; ++bad.b.atomicReq.monitor.generation; assert(!fair.continuation(bad));
            const auto deadline=fair.turn(64)->deadline;
            assert(fair.turn(64)->deadline==deadline);
            fair.claim(64); assert(!fair.continuation(sc));
            fair.release(64,atomicKey(m));
        }
        assert(!fair.waiters() && !fair.turns() && fair.grants==owners && fair.releases==owners);
    }
    AtomicReservation tokens(2);
    AtomicKey a{{1,0,0},1},b{{1,1,0},1},c{{1,2,0},1};
    MonitorId monitor{3,7,1};
    assert(tokens.acquire(a) && tokens.acquire(b) && !tokens.acquire(c));
    auto first=tokens.reserve(64,a.stream,5,10,monitor,a);
    auto second=tokens.reserve(64,b.stream,8,100,monitor,b);
    assert(first.id && second.id);
    auto expired=tokens.expire(10+AtomicLeaseTicks);
    assert(expired.size()==1 && expired[0].id==first.id);
    assert(!tokens.consume(64,b.stream,second.id,8,MonitorId{3,7,2}).valid);
    assert(tokens.consume(64,b.stream,second.id,8,monitor).valid);
    assert(!tokens.consume(64,b.stream,second.id,8,monitor).valid);
    AtomicReplay replay(2);
    CoherenceMessage ll; ll.h.reqId=1; ll.b.atomicReq.sessionId=1;
    assert(replay.reserve(ll) && replay.reserveContinuation(ll));
    auto other=ll; other.h.reqId=2; assert(!replay.reserve(other));
    const auto key=atomicKey(ll);
    assert(replay.reserve(other,&key)); // full window cannot block continuation
    UBAtomicRespBody result; replay.commit(ll,result);
    assert(replay.retire(key.stream,1) && replay.inflight()==1);
    std::cout << "atomic_liveness_reference_test PASS (8/32 FIFO, identity, precise expiry, credits)\n";
}
