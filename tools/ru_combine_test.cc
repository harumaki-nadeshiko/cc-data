// Run only in ubcc-dev:ubuntu20.04. Each flag value uses a fresh process.
#include "modules/ubiomodule/UBCCController.hh"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <vector>
using namespace cc::glob;

struct Capture : UBCCOutboundIf {
    std::vector<CoherenceMessage> invalidates, grants;
    bool sendRecallReq(const CoherenceMessage &) override { return true; }
    bool sendInvalidateReq(const CoherenceMessage &m) override {
        invalidates.push_back(m); return true;
    }
    bool sendUpgradeAckNotify(const CoherenceMessage &) override {
        assert(!std::getenv("UBCC_RU_COMBINE") || std::strcmp(std::getenv("UBCC_RU_COMBINE"),"1"));
        return true;
    }
    bool sendUpgradeResp(const CoherenceMessage &) override { return true; }
    bool sendGrantPush(const CoherenceMessage &m) override {
        grants.push_back(m); return true;
    }
};

struct LookupHost : UBCCHostIf {
    unsigned reads = 0;
    uint64_t hostCurrentTick() const override { return 1; }
    void hostIssueBackstoreRead(uint64_t) override { ++reads; }
    void hostIssueBackstoreWrite(uint64_t) override {}
    void hostIssueBackstoreDelete(uint64_t) override {}
    void readDsmData(uint64_t, std::function<void(const uint8_t*)>) override {}
    void writeDsmData(uint64_t, const uint8_t*) override {}
};

int main()
{
    const char *flag = std::getenv("UBCC_RU_COMBINE");
    const bool enabled = flag && std::strcmp(flag, "1") == 0;
    constexpr uint64_t pa = 0x10003600, epoch = 9, id = 123;
    UBCCController c(0, 0, nullptr, 64, 0, 0, 1, 3);
    Capture out;
    c.setOutbound(&out);
    assert(c.debugSeedResidentForTest(pa, static_cast<int>(MESIState::G_S),
                                     7, epoch, false));
    auto read = [&](uint64_t requestId, uint64_t *grantEpoch = nullptr) {
        return c.processOuterRequest(pa, UBCC_OuterReqType::GlobalReadUnique,
            true, 2, 0, epoch, requestId, nullptr, nullptr, nullptr, nullptr,
            nullptr, nullptr, grantEpoch);
    };
    assert(static_cast<int>(read(id)) < 0);
    if (!enabled) {
        assert(read(id)==UBCC_OuterGrantType::SplitRequired);
        assert(out.invalidates.empty() && out.grants.empty());
        assert(c.getEpochForLine(pa) == epoch);
        // No unique grant exists. Recover using actual Shared/Clear then a
        // separate permission-only Upgrade/Done; never call shutdown.
        constexpr uint64_t dataId=id+1, upgradeId=id+2;
        assert(c.processOuterRequest(pa,UBCC_OuterReqType::GlobalReadShared,
            false,2,0,epoch,dataId)==UBCC_OuterGrantType::GlobalGrantShared);
        assert(c.processClear(pa,2,epoch,dataId));
        assert(c.getOwnerForLine(pa)==-1);
        assert(c.processOuterUpgradeReq(pa,2,epoch+1,upgradeId,1,
            UBCC_UpgradeCause::LocalStoreUpgrade,nullptr,nullptr,0));
        assert(out.invalidates.size()==2);
        assert(c.processInvalidationAck(pa,0,epoch+1,upgradeId));
        assert(c.processInvalidationAck(pa,1,epoch+1,upgradeId));
        assert(c.getEpochForLine(pa)==epoch+1);
        assert(c.processOuterUpgradeDone(pa,2,epoch+1,upgradeId,0));
        assert(c.getOwnerForLine(pa)==2 && c.getEpochForLine(pa)==epoch+2);
        std::puts("ru_combine_test: PASS OFF (SplitRequired -> RS/Clear -> Upgrade/Done)");
        return 0;
    }
    assert(out.invalidates.size() == 2 && out.grants.empty());
    for (const auto &m : out.invalidates) {
        assert(m.h.targetNode != 2 && m.h.reqId == id);
    }
    // Exact retry neither duplicates invalidates nor grants early.
    assert(static_cast<int>(read(id)) < 0);
    assert(out.invalidates.size() == 2);
    assert(!c.processClear(pa, 2, epoch, id));
    assert(!c.processInvalidationAck(pa, 0, epoch, id + 1));
    assert(c.processInvalidationAck(pa, 0, epoch, id));
    c.processInvalidationAck(pa, 0, epoch, id); // duplicate must not drain node1
    assert(out.grants.empty() && c.getEpochForLine(pa) == epoch);
    assert(c.processInvalidationAck(pa, 1, epoch, id));
    assert(out.grants.size() == 1);
    uint64_t grantedEpoch = 0;
    assert(read(id, &grantedEpoch) == UBCC_OuterGrantType::GlobalGrantModified);
    assert(grantedEpoch == epoch + 1);
    assert(static_cast<int>(read(id + 1)) < 0);
    assert(!c.processOuterUpgradeDone(pa, 2, epoch, id));
    assert(!c.processClear(pa, 1, epoch, id));
    assert(!c.processClear(pa, 2, epoch, id + 1));
    assert(c.processClear(pa, 2, epoch, id));
    assert(c.getEpochForLine(pa) == epoch + 1);
    assert(c.getOwnerForLine(pa) == 2);
    assert(c.processClear(pa, 2, epoch, id)); // tombstone replay, no second commit
    assert(c.getEpochForLine(pa) == epoch + 1);
    assert(static_cast<int>(read(id)) < 0); // completed request cannot recreate grant
    // Existing singleton sharer has no invalidate targets, but still needs
    // data and exactly one unique grant/Clear (not UpgradeDone).
    constexpr uint64_t singleton = pa + 64;
    assert(c.debugSeedResidentForTest(singleton, static_cast<int>(MESIState::G_S),
                                     4, epoch, false));
    assert(c.processOuterRequest(singleton, UBCC_OuterReqType::GlobalReadUnique,
        true, 2, 0, epoch, id + 2) == UBCC_OuterGrantType::GlobalGrantModified);
    assert(out.invalidates.size() == 2);
    assert(c.findOutstanding(singleton)->opType == OpType::GRANT_HANDSHAKE);
    assert(c.processClear(singleton, 2, epoch, id + 2));
    assert(c.getOwnerForLine(singleton) == 2);
    // An epoch reservation superseded before Clear must never commit.
    constexpr uint64_t superseded = pa + 128;
    assert(c.debugSeedResidentForTest(superseded, static_cast<int>(MESIState::G_S),
                                     4, epoch, false));
    assert(c.processOuterRequest(superseded, UBCC_OuterReqType::GlobalReadUnique,
        true, 2, 0, epoch, id + 3) == UBCC_OuterGrantType::GlobalGrantModified);
    // Deliberately corrupt the reservation through the test inspection API;
    // debugSeedResidentForTest does not overwrite an existing directory entry.
    c.findOutstanding(superseded)->reservedEpoch += 2;
    assert(!c.processClear(superseded, 2, epoch, id + 3));
    assert(c.getEpochForLine(superseded) == epoch);
    // A competing RU queues behind the first winner. It must recall that
    // winner after Clear, rather than reuse the old shared HomeMemory value.
    constexpr uint64_t contested = pa + 192;
    assert(c.debugSeedResidentForTest(contested, static_cast<int>(MESIState::G_S),
                                     7, epoch, false));
    assert(static_cast<int>(c.processOuterRequest(contested,
        UBCC_OuterReqType::GlobalReadUnique, true, 2, 0, epoch, id + 4)) < 0);
    assert(static_cast<int>(c.processOuterRequest(contested,
        UBCC_OuterReqType::GlobalReadUnique, true, 1, 0, epoch, id + 5)) < 0);
    assert(c.processInvalidationAck(contested, 0, epoch, id + 4));
    assert(c.processInvalidationAck(contested, 1, epoch, id + 4));
    assert(c.processClear(contested, 2, epoch, id + 4));
    const auto *next = c.findOutstanding(contested);
    assert(next && next->opType == OpType::RECALL);
    assert(next->requesterNode == 1 && next->reqId == id + 5);
    assert(next->dataSource == GrantDataSource::RecallBuffer);
    // A resident miss must replay as Read/RU, not Upgrade, after metadata fill.
    UBCCController spilled(0, 0, nullptr, 64, 128, 0, 1, 3);
    Capture replayOut;
    LookupHost host;
    spilled.setOutbound(&replayOut);
    spilled.setHost(&host);
    spilled.setResidentOverflowPolicy(ResidentOverflowPolicy::Spill);
    spilled.setH64BloomAllMisses(true);
    constexpr uint64_t spillPa = pa + 256;
    assert(static_cast<int>(spilled.processOuterRequest(spillPa,
        UBCC_OuterReqType::GlobalReadUnique, true, 2, 0, epoch, id + 6)) < 0);
    assert(host.reads == 1);
    BackstoreCompletion completion;
    completion.linePa = spillPa;
    completion.op = BackstoreOp::Lookup;
    completion.status = BackstoreStatus::Ok;
    completion.found = true;
    completion.state = MESIState::G_S;
    completion.sharersMask = 7;
    completion.epoch = epoch;
    spilled.onBackstoreH64Complete(completion);
    assert(replayOut.invalidates.size() == 2);
    assert(spilled.findOutstanding(spillPa)->opType == OpType::INVALIDATE);
    assert(spilled.processInvalidationAck(spillPa, 0, epoch, id + 6));
    assert(spilled.processInvalidationAck(spillPa, 1, epoch, id + 6));
    assert(spilled.processClear(spillPa, 2, epoch, id + 6));
    assert(spilled.getOwnerForLine(spillPa) == 2);
    std::puts("ru_combine_test: PASS ON (barrier, retry, epoch, Clear-only commit)");
}
