#include "modules/ubiomodule/UBCCController.hh"
#include "modules/ubiomodule/UpgradeWire.hh"
#include "protocol/RURecovery.hh"
#include <cassert>
#include <cstdio>
#include <vector>

using namespace cc::glob;
struct WireCapture : UBCCOutboundIf {
    std::vector<CoherenceMessage> invalidates;
    bool sendRecallReq(const CoherenceMessage &) override {return true;}
    bool sendInvalidateReq(const CoherenceMessage &m) override {invalidates.push_back(m);return true;}
    bool sendUpgradeAckNotify(const CoherenceMessage &) override {return true;}
    bool sendUpgradeResp(const CoherenceMessage &) override {return true;}
    bool sendGrantPush(const CoherenceMessage &) override {return true;}
};
int main() {
    cc::order::HomeOrder home;
    CoherenceMessage parent;
    parent.h.homeLinePa=0x10003600;parent.h.srcNode=1;parent.h.srcSocket=0;
    parent.h.requesterNode=1;parent.h.reqId=7;parent.h.epoch=8;
    parent.h.order.stream={13,2,3,4};parent.h.order.seq=10;
    parent.b.readReq.neededPerm=1;
    parent.b.readReq.recoveryVersion=cc::ru::WireVersion;
    parent.b.readReq.capabilities=cc::ru::SplitCapability;
    assert(home.accept(parent,1));
    assert(home.rememberSplitRead(parent));
    assert(home.splitReadKnown(parent));
    auto mismatch=parent;mismatch.h.epoch++;
    assert(!home.accept(mismatch,2));
    assert(!home.splitReadKnown(mismatch));
    auto child=parent;child.h.type=CoherenceMessageType::UpgradeReq;
    child.h.reqId=9;child.h.epoch=11;
    child.b.upgradeReq=UBUpgradeReqBody{};
    child.b.upgradeReq.parentReadReqId=7;child.b.upgradeReq.parentReadEpoch=8;
    child.b.upgradeReq.recoveryVersion=cc::ru::WireVersion;
    assert(home.accept(child,2));
    assert(!home.completed(parent));
    home.completeTuple(CoherenceMessageType::UpgradeReq,parent.h.homeLinePa,1,0,9,11);
    assert(home.completed(parent));
    home.completeTuple(CoherenceMessageType::UpgradeReq,parent.h.homeLinePa,1,0,9,11);
    assert(home.completed(parent));
    cc::ru::Retry retry;
    for (int i=0;i<9;++i) retry.sent(retry.next);
    assert(retry.blocked && retry.attempts==9);
    const auto deadline=retry.next;
    assert(!retry.due(deadline-1) && retry.due(deadline));
    retry.progress();assert(!retry.blocked && retry.attempts==0);
    cc::ru::AfterLedger ledger(2);
    cc::ru::After dirty{13,90,7,1,cc::ru::EvictKind::DirtyOwnerReturn};
    assert(!ledger.done(0,0x10003600,dirty)); // unknown after is NOT done
    assert(ledger.admit(0,0x10003600,dirty));
    assert(!ledger.done(0,0x10003600,dirty));
    auto wrong=dirty;wrong.epoch++;
    assert(!ledger.complete(0,0x10003600,wrong));
    assert(!ledger.complete(1,0x10003600,dirty));
    assert(ledger.complete(0,0x10003600,dirty));
    assert(ledger.done(0,0x10003600,dirty));
    assert(!ledger.done(0,0x10003640,dirty));
    assert(ledger.complete(0,0x10003600,dirty));
    auto clean=dirty;clean.reqId++;clean.kind=cc::ru::EvictKind::CleanOwnerReturn;
    assert(ledger.admit(0,0x10003600,clean));
    auto full=clean;full.reqId++;
    assert(!ledger.admit(0,0x10003600,full));
    assert(!ledger.consume(0,0x10003600,clean));
    assert(ledger.consume(0,0x10003600,dirty));
    UBCCController directory(0,0,nullptr,64,0,0,1,2);
    assert(directory.debugSeedResidentForTest(0x10005000,int(MESIState::G_M),1,9,true));
    assert(!directory.processEvict(0x10005000,0,9));
    assert(directory.getOwnerForLine(0x10005000)==0);
    assert(directory.debugSeedResidentForTest(0x10005040,int(MESIState::G_E),1,9,false));
    assert(directory.processEvict(0x10005040,0,9));
    assert(directory.getOwnerForLine(0x10005040)==-1);
    // Unknown/changed predecessor cannot release a successor, even after time.
    auto lost=clean;lost.reqId=100;
    assert(ledger.admit(0,0x10006000,lost));
    for(unsigned i=0;i<1000;++i) assert(!ledger.done(0,0x10006000,lost));
    assert(ledger.complete(0,0x10006000,lost));
    assert(ledger.done(0,0x10006000,lost));
    auto late=child;late.h.order.stream.session++;
    assert(!home.splitUpgradeParentKnown(late));
    late=child;late.h.epoch++;
    assert(!home.accept(late,999));
    auto wrongAfter=dirty;wrongAfter.source=0;
    assert(!ledger.done(0,0x10006000,wrongAfter));
    auto parentAfter=parent;parentAfter.h.reqId=30;parentAfter.b.readReq.after=dirty;
    assert(home.accept(parentAfter,1000));
    assert(!home.readAfterSatisfied(parentAfter));
    assert(home.satisfyReadAfter(parentAfter));
    assert(home.readAfterSatisfied(parentAfter));
    auto reordered=parentAfter;reordered.b.readReq.after.epoch++;
    assert(!home.accept(reordered,1001));
    assert(!home.readAfterSatisfied(reordered));
    // Completing a later predecessor is not proof for an earlier one, and
    // consuming one exact receipt must leave other sockets' receipts intact.
    cc::ru::AfterLedger interleaved(4);
    auto earlier=dirty;
    auto later=dirty;later.reqId++;later.source++;
    assert(interleaved.admit(0,0x10007000,earlier));
    assert(interleaved.admit(0,0x10007000,later));
    assert(interleaved.complete(0,0x10007000,later));
    assert(!interleaved.done(0,0x10007000,earlier));
    assert(interleaved.consume(0,0x10007000,later));
    assert(interleaved.size()==1);
    assert(interleaved.complete(0,0x10007000,earlier));
    assert(interleaved.done(0,0x10007000,earlier));
    assert(!interleaved.done(0,0x10007000,later));
    assert(interleaved.consume(0,0x10007000,earlier));
    assert(interleaved.size()==0);
    // Exercise the real Upgrade wire handler and the Home ledger together.
    UBCCController wire(0,0,nullptr,64,0,0,1,2);
    WireCapture output;wire.setOutbound(&output);
    parent.h.flags=CFLAG_WRITE_INTENT;
    assert(wire.debugSeedResidentForTest(parent.h.homeLinePa,int(MESIState::G_S),3,8,false));
    assert(wire.acceptOuterOrder(parent) && wire.rememberSplitRead(parent));
    child.h.flags=0;child.b.upgradeReq.desiredPerm=1;
    CoherenceMessage response;bool hasResponse=false;
    assert(handleOuterUpgradeWire(wire,0,0,child,response,hasResponse));
    assert(hasResponse && (response.h.flags&CFLAG_ACCEPTED));
    assert(response.b.upgradeResp.upgradeTargetMask==1);
    assert(!wire.outerOrderCompleted(parent));
    assert(handleOuterUpgradeWire(wire,0,0,child,response,hasResponse));
    assert(output.invalidates.size()==1); // replay does not fan out twice
    assert(wire.processInvalidationAck(parent.h.homeLinePa,0,8,9));
    assert(handleOuterUpgradeWire(wire,0,0,child,response,hasResponse));
    assert(response.b.upgradeResp.upgradeTargetMask==0 && response.b.upgradeResp.grantEpoch==9);
    assert(!wire.outerOrderCompleted(parent));
    assert(wire.processOuterUpgradeDone(parent.h.homeLinePa,1,11,9,0));
    assert(wire.outerOrderCompleted(parent));
    assert(wire.processOuterUpgradeDone(parent.h.homeLinePa,1,11,9,0));
    assert(wire.getEpochForLine(parent.h.homeLinePa)==9);
    std::puts("ru_recovery_test PASS parent retained/child exact completion/duplicate/recovery backoff");
}
