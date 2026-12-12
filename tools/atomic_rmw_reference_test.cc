#include "protocol/AtomicRmw.hh"
#include "protocol/AtomicReplay.hh"
#include "protocol/AtomicReservation.hh"
#include <array>
#include <cassert>
#include <iostream>
using namespace cc::glob;
int main()
{
    for(unsigned size:{4U,8U}) for(unsigned offset=0;offset+size<=64;offset+=size) {
        std::array<uint8_t,64> data; data.fill(0xa5);
        UBAtomicReqBody d; d.size=size; d.offset=offset; d.op=AtomicOp::FetchAdd; d.operand=1;
        encodeLE(data.data()+offset,size,~0ULL);
        const auto before=data;
        auto r=evaluateAtomic(d,data.data());
        assert(r.oldValue==(size==4?0xffffffffULL:~0ULL) && r.didWrite);
        assert(decodeLE(data.data()+offset,size)==0);
        for(unsigned i=0;i<64;++i) if(i<offset||i>=offset+size) assert(data[i]==before[i]);
        d.op=AtomicOp::CompareExchange; d.compare=1; d.operand=7;
        r=evaluateAtomic(d,data.data()); assert(!r.success&&!r.didWrite&&r.oldValue==0);
        d.compare=0; d.operand=0;
        r=evaluateAtomic(d,data.data()); assert(r.success&&r.didWrite);
        d.op=AtomicOp::Exchange; d.operand=77;
        r=evaluateAtomic(d,data.data()); assert(r.oldValue==0&&r.didWrite);
        d.op=AtomicOp::StoreConditional;
        r=evaluateAtomic(d,data.data(),false); assert(!r.success&&!r.didWrite);
        r=evaluateAtomic(d,data.data(),true); assert(r.success&&r.didWrite);
    }
    UBAtomicReqBody illegal; illegal.offset=63;
    assert(validateAtomicDesc(illegal,0)==AtomicStatus::InvalidArgument);
    illegal.size=16; assert(validateAtomicDesc(illegal,0)==AtomicStatus::Unsupported);
    for(unsigned kind=0;kind<8;++kind) {
        UBAtomicReqBody bad; uint64_t address=0;
        switch(kind) {
          case 0: bad.offset=63; break;
          case 1: bad.offset=1; break;
          case 2: bad.size=16; break;
          case 3: bad.op=static_cast<AtomicOp>(255); break;
          case 4: bad.version=1; break;
          case 5: bad.options=1; break;
          case 6: bad.failureOrder=AtomicOrder::Release; break;
          case 7: address=1; break;
        }
        assert(validateAtomicDesc(bad,address)!=AtomicStatus::Completed);
        if(kind!=7) {
            std::array<uint8_t,64> bytes; bytes.fill(0x5a); const auto before=bytes;
            const auto failed=evaluateAtomic(bad,bytes.data());
            assert(failed.status!=AtomicStatus::Completed && !failed.didWrite && bytes==before);
        }
    }
    AtomicReplay replay(4);
    CoherenceMessage m; m.h.type=CoherenceMessageType::AtomicReq;
    m.h.reqId=1; m.b.atomicReq=UBAtomicReqBody{}; m.b.atomicReq.sessionId=101;
    assert(replay.reserve(m)); assert(replay.lookup(m)==AtomicStatus::InProgress);
    auto changed=m; changed.b.atomicReq.operand=12;
    assert(replay.lookup(changed)==AtomicStatus::ProtocolError);
    UBAtomicRespBody r; r.oldValue=13;
    replay.commit(m,r);
    UBAtomicRespBody got; assert(replay.lookup(m,&got)==AtomicStatus::Completed&&got.oldValue==13);
    auto second=m; second.h.reqId=2; assert(replay.reserve(second));
    assert(!replay.retire(atomicKey(m).stream,2)); // in-progress hole
    replay.commit(second,r);
    assert(replay.retire(atomicKey(m).stream,2));
    assert(replay.lookup(m)==AtomicStatus::StaleRequest);
    assert(!replay.reserve(m));
    auto far=m; far.h.reqId=7; assert(!replay.reserve(far));
    AtomicRetirement retirement;
    assert(retirement.received(2)==0); assert(retirement.received(1)==2);
    AtomicReservation reservations(2);
    auto token=reservations.reserve(64,atomicKey(m).stream,3);
    assert(token.id);
    assert(!reservations.consume(64,atomicKey(m).stream,token.id,2).valid);
    auto claim=reservations.consume(64,atomicKey(m).stream,token.id,3);
    assert(claim.valid); reservations.revoke(64);
    assert(reservations.validateClaim(claim,64));
    auto aba=reservations.reserve(64,atomicKey(m).stream,4);
    auto revoked=reservations.revoke(64); assert(revoked.size()==1);
    assert(!reservations.consume(64,atomicKey(m).stream,aba.id,4).valid);
    std::cout<<"atomic_rmw_reference_test PASS\n";
}
