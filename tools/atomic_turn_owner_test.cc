// Deterministic controller regression; compile and execute only in Docker.
#include "modules/ubiomodule/UBCCController.hh"
#include <cassert>
#include <iostream>
using namespace cc::glob;

struct TurnHost : UBCCHostIf {
    uint64_t tick=1;
    uint8_t data[64]{};
    uint64_t hostCurrentTick() const override { return tick; }
    void hostIssueBackstoreRead(uint64_t) override {}
    void hostIssueBackstoreWrite(uint64_t) override {}
    void hostIssueBackstoreDelete(uint64_t) override {}
    void readDsmData(uint64_t, std::function<void(const uint8_t*)> cb) override { cb(data); }
    void writeDsmData(uint64_t, const uint8_t *p) override { std::memcpy(data,p,64); }
};
struct TurnOutput : UBCCOutboundIf {
    std::vector<CoherenceMessage> results;
    std::vector<CoherenceMessage> invalidates;
    bool sendRecallReq(const CoherenceMessage &) override { return true; }
    bool sendInvalidateReq(const CoherenceMessage &m) override { invalidates.push_back(m); return true; }
    bool sendUpgradeAckNotify(const CoherenceMessage &) override { return true; }
    bool sendUpgradeResp(const CoherenceMessage &m) override { results.push_back(m); return true; }
    bool sendGrantPush(const CoherenceMessage &m) override { results.push_back(m); return true; }
};
int main() {
    TurnHost host;
    TurnOutput out;
    UBCCController c(0,0,nullptr,64,0,0,1,3);
    c.setHost(&host); c.setOutbound(&out);
    constexpr uint64_t line=0x10003600;
    assert(c.debugSeedResidentForTest(line,static_cast<int>(MESIState::G_I),0,1,false));
    CoherenceMessage ll;
    ll.h.homeLinePa=line; ll.h.reqId=1;
    ll.b.atomicReq.version=2;
    ll.b.atomicReq.sessionId=1; ll.b.atomicReq.op=AtomicOp::ReserveRead;
    ll.b.atomicReq.size=8; ll.b.atomicReq.monitor={0,0,1};
    c.processAtomicRequest(ll);
    host.tick+=1000; c.wakeup(); c.wakeup();
    assert(!out.results.empty());
    auto result=out.results.back().b.atomicResp;
    assert(result.reservationId && result.status==AtomicStatus::Completed);
    auto sc=ll; sc.h.reqId=2; sc.b.atomicReq.op=AtomicOp::StoreConditional;
    sc.b.atomicReq.reservationId=result.reservationId;
    sc.b.atomicReq.reservationEpoch=result.committedEpoch;
    sc.b.atomicReq.operand=99;
    // Ordinary demand has a home-owned FIFO ticket while the LL turn is held.
    // Do not retransmit it: SC completion must actively deliver its grant.
    assert(static_cast<int>(c.processOuterRequest(line,UBCC_OuterReqType::GlobalReadShared,
        false,1,0,77,77))<0);
    // No intervening wakeup: message-path expiry must release the turn. The
    // older ordinary Read is serviced before this now non-continuation SC.
    host.tick+=AtomicLeaseTicks+1;
    c.processAtomicRequest(sc);
    host.tick+=1000; c.wakeup(); c.wakeup();
    // Expiry creates a real revoke debt. The fixture must acknowledge it;
    // accepting send() is not the same thing as receiving InvalidateAck.
    for (auto revoke : out.invalidates) {
        revoke.h.type=CoherenceMessageType::InvalidateAck;
        revoke.h.srcNode=revoke.h.dstNode; revoke.h.srcSocket=revoke.h.dstSocket;
        assert(c.processAtomicChild(revoke));
    }
    c.wakeup(); c.wakeup();
    const auto snapshot=c.responsibilitySnapshot(false);
    assert(snapshot.find("atomic_turns=0")!=std::string::npos);
    assert(snapshot.find("atomic_continuation_credits=0")!=std::string::npos);
    assert(host.data[0]==0);
    c.wakeup();
    auto *grant=c.findOutstanding(line);
    assert(grant && grant->reqId==77 && grant->stage==OpStage::WAITING_CLEAR);
    bool pushed=false;
    for(const auto &m:out.results)
        if(m.h.type==CoherenceMessageType::ReadResp && m.h.reqId==77) pushed=true;
    assert(pushed);
    const auto responses=out.results.size();
    const auto beforeClearEpoch=c.getEpochForLine(line);
    // No Clear: retry must retain the exact outstanding and cannot commit it.
    host.tick+=1000001; c.wakeup();
    assert(out.results.size()>responses && c.findOutstanding(line)->reqId==77);
    assert(c.getEpochForLine(line)==beforeClearEpoch);
    assert(c.processClear(line,1,77,77,0));
    // SC now recalls the real shared grant. Acknowledge each actual child;
    // never reinterpret a ReadResp union as an AtomicResp.
    size_t acked=out.invalidates.size();
    bool completed=false;
    for(unsigned round=0;round<10 && !completed;++round) {
        host.tick+=1000; c.wakeup();
        while(acked<out.invalidates.size()) {
            auto ack=out.invalidates[acked++];
            ack.h.type=CoherenceMessageType::InvalidateAck;
            ack.h.srcNode=ack.h.dstNode; ack.h.srcSocket=ack.h.dstSocket;
            assert(c.processAtomicChild(ack));
        }
        for(const auto &m:out.results) if(m.h.type==CoherenceMessageType::AtomicResp &&
            m.h.reqId==2 && m.b.atomicResp.status==AtomicStatus::Completed) {
            result=m.b.atomicResp; completed=true;
        }
    }
    assert(completed && !result.success && !result.didWrite && host.data[0]==0);
    // A queued Upgrade whose sharer membership is lost must send a terminal
    // rejection proactively, and remove its FIFO ticket (not block later LL).
    TurnHost host2; TurnOutput out2;
    UBCCController u(0,0,nullptr,64,0,0,1,3);
    u.setHost(&host2); u.setOutbound(&out2);
    assert(u.debugSeedResidentForTest(line,static_cast<int>(MESIState::G_I),0,1,false));
    u.processAtomicRequest(ll); host2.tick+=1000; u.wakeup(); u.wakeup();
    // Test fixture introduces a clean sharer, then legitimately loses it before
    // replay. The turn itself remains owned by the original LL reservation.
    DirEntry entry; assert(u.directory().lookup(line,entry));
    entry.state=MESIState::G_S; entry.sharersMask=2; u.directory().update(line,entry);
    bool notSharer=false,deferred=false;
    assert(!u.processOuterUpgradeReq(line,1,entry.epoch,88,1,
        UBCC_UpgradeCause::LocalStoreUpgrade,&notSharer,&deferred,0));
    assert(deferred && !notSharer);
    entry.state=MESIState::G_I; entry.sharersMask=0; u.directory().update(line,entry);
    host2.tick+=AtomicLeaseTicks+1; u.wakeup();
    for(auto revoke:out2.invalidates) {
        revoke.h.type=CoherenceMessageType::InvalidateAck;
        revoke.h.srcNode=revoke.h.dstNode; revoke.h.srcSocket=revoke.h.dstSocket;
        assert(u.processAtomicChild(revoke));
    }
    u.wakeup();
    bool rejected=false;
    for(const auto &m:out2.results)
        if(m.h.type==CoherenceMessageType::UpgradeResp && m.h.reqId==88 && (m.h.flags&CFLAG_BUSY)) rejected=true;
    assert(rejected);
    // Exact owner cancellation before lease expiry, duplicate release, then
    // atomic result ACK and delayed SC: neither ACK nor replay invents a lease.
    TurnHost host3; TurnOutput out3;
    UBCCController v(0,0,nullptr,64,0,0,1,3);
    v.setHost(&host3); v.setOutbound(&out3);
    assert(v.debugSeedResidentForTest(line,static_cast<int>(MESIState::G_I),0,1,false));
    v.processAtomicRequest(ll); host3.tick+=1000; v.wakeup(); v.wakeup();
    const auto token=out3.results.back().b.atomicResp;
    CoherenceMessage release;
    release.h.homeLinePa=line;
    release.b.reservationRelease.sessionId=1;
    release.b.reservationRelease.llReqId=1;
    release.b.reservationRelease.monitor=ll.b.atomicReq.monitor;
    release.b.reservationRelease.token=token.reservationId;
    release.b.reservationRelease.tokenEpoch=token.committedEpoch;
    release.b.reservationRelease.turnGeneration=token.turnGeneration;
    v.processReservationRelease(release); v.processReservationRelease(release);
    assert(out3.invalidates.size()==1);
    auto ack=out3.invalidates.front(); ack.h.type=CoherenceMessageType::InvalidateAck;
    ack.h.srcNode=ack.h.dstNode; ack.h.srcSocket=ack.h.dstSocket;
    assert(v.processAtomicChild(ack));
    CoherenceMessage resultAck; resultAck.b.atomicAck.sessionId=1;
    resultAck.b.atomicAck.retireThrough=1;
    assert(v.processAtomicAck(resultAck));
    auto late=sc; late.b.atomicReq.reservationId=token.reservationId;
    late.b.atomicReq.reservationEpoch=token.committedEpoch;
    v.processAtomicRequest(late); host3.tick+=1000; v.wakeup(); v.wakeup();
    assert(out3.results.back().h.type==CoherenceMessageType::AtomicResp);
    assert(!out3.results.back().b.atomicResp.success);
    assert(v.responsibilitySnapshot(false).find("atomic_turns=0")!=std::string::npos);
    c.processAtomicRequest(sc); // replay cannot reacquire the old turn
    assert(out.results.back().h.type==CoherenceMessageType::AtomicResp);
    assert(!out.results.back().b.atomicResp.success);
    std::cout << "atomic_turn_owner_test PASS (expired claim, exact release, duplicate SC)\n";
}
