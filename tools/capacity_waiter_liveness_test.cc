// Regression for TC132: an unrelated writeback completion must not let a
// capacity waiter replay itself forever while its target set remains full.

#include "modules/ubiomodule/UBCCController.hh"
#include "modules/ubiomodule/UpgradeWire.hh"
#include "protocol/TestOnlyOrderFaults.hh"

#include <cassert>
#include <cstdio>
#include <cstring>
#include <functional>
#include <vector>
#include <sys/wait.h>
#include <unistd.h>

using namespace cc::glob;

class HoldBackstoreHost final : public UBCCHostIf
{
  public:
    uint64_t lastWritePa = 0;
    uint8_t lastWriteData[64] = {};

    uint64_t hostCurrentTick() const override { return 1; }
    void hostIssueBackstoreRead(uint64_t) override {}
    void hostIssueBackstoreWrite(uint64_t) override {}
    void hostIssueBackstoreDelete(uint64_t) override {}
    void readDsmData(uint64_t, std::function<void(const uint8_t*)> cb) override
    {
        if (cb) cb(nullptr);
    }
    void writeDsmData(uint64_t pa, const uint8_t *data) override
    {
        lastWritePa = pa;
        if (data) std::memcpy(lastWriteData, data, sizeof(lastWriteData));
    }
};

class CaptureOutbound final : public UBCCOutboundIf
{
  public:
    int recallCount = 0;
    int invalidateCount = 0;
    CoherenceMessage lastRecall;
    CoherenceMessage lastInvalidate;
    std::vector<CoherenceMessage> grants;
    int grantPushAttempts = 0;
    int rejectedGrantPushes = 0;
    std::function<void(const CoherenceMessage&)> onUpgradeAck;

    bool sendRecallReq(const CoherenceMessage &msg) override
    {
        ++recallCount;
        lastRecall = msg;
        return true;
    }
    bool sendInvalidateReq(const CoherenceMessage &msg) override
    {
        ++invalidateCount;
        lastInvalidate = msg;
        return true;
    }
    bool sendUpgradeAckNotify(const CoherenceMessage &msg) override
    {
        if (onUpgradeAck) onUpgradeAck(msg);
        return true;
    }
    bool sendUpgradeResp(const CoherenceMessage&) override { return true; }
    bool sendGrantPush(const CoherenceMessage &msg) override
    {
        ++grantPushAttempts;
        if (rejectedGrantPushes > 0) {
            --rejectedGrantPushes;
            return false;
        }
        grants.push_back(msg);
        return true;
    }
};

class SynchronousUpgradeFillHost final : public UBCCHostIf
{
  public:
    UBCCController *controller = nullptr;
    uint64_t hostCurrentTick() const override { return 1; }
    void hostIssueBackstoreRead(uint64_t pa) override {
        controller->onBackstoreFillComplete(pa, true, {MESIState::G_S, 4, 7});
    }
    void hostIssueBackstoreWrite(uint64_t) override {}
    void hostIssueBackstoreDelete(uint64_t) override {}
    void readDsmData(uint64_t, std::function<void(const uint8_t*)> cb) override {
        if (cb) cb(nullptr);
    }
    void writeDsmData(uint64_t, const uint8_t*) override {}
};

class RetryLookupHost final : public UBCCHostIf
{
  public:
    UBCCController *controller = nullptr;
    int lookupCount = 0;

    uint64_t hostCurrentTick() const override { return lookupCount + 1; }
    void hostIssueBackstoreRead(uint64_t pa) override
    {
        ++lookupCount;
        assert(controller);
        BackstoreCompletion completion;
        completion.linePa = pa;
        completion.op = BackstoreOp::Lookup;
        completion.status = lookupCount == 1
            ? BackstoreStatus::RetryableBusy
            : BackstoreStatus::Ok;
        completion.found = false;
        controller->onBackstoreH64Complete(completion);
    }
    void hostIssueBackstoreWrite(uint64_t) override {}
    void hostIssueBackstoreDelete(uint64_t) override {}
    void readDsmData(uint64_t, std::function<void(const uint8_t*)> cb) override
    {
        if (cb) cb(nullptr);
    }
    void writeDsmData(uint64_t, const uint8_t*) override {}
};

int
main()
{
    // TC262: preserve an accepted Clear's exact receipt through the real
    // controller stamping boundary after HomeOrder has compacted its ReadReq.
    {
        const char *gate = std::getenv("EP_SE_PRIMITIVES");
        const std::string savedGate = gate ? gate : "";
        setenv("EP_SE_PRIMITIVES", "1", 1);
        UBCCController c(0, 0, nullptr, 64, 0, 64, 1, 3);
        HoldBackstoreHost h;
        CaptureOutbound out;
        c.setHost(&h); c.setOutbound(&out); c.setBatchRsEnabled(true);
        constexpr uint64_t pa = 0x10001000;
        assert(c.debugSeedResidentForTest(pa, int(MESIState::G_S), 1, 20, false));
        CoherenceMessage read;
        read.h.type = CoherenceMessageType::ReadReq;
        read.h.srcNode = read.h.requesterNode = 1;
        read.h.dstNode = read.h.homeNode = 0;
        read.h.homeLinePa = pa; read.h.reqId = 6001;
        read.h.order.stream = {901, 1, 1, 17};
        read.h.order.seq = 9; read.h.order.flags = cc::order::Store;
        cc::order::setInjectionEpoch(read.h.order, (0x121ULL << 32) | 1);
        assert(c.acceptOuterOrder(read));
        assert(c.debugEnqueuePendingRequesterForTest(pa, 1, 0, true, 5, 6001));
        c.debugReplayPendingRequestersForTest(pa);
        const auto *live = c.findOutstanding(pa);
        assert(live && live->stage == OpStage::WAITING_CLEAR);
        auto clear = read;
        clear.h.type = CoherenceMessageType::ClearReq;
        clear.h.epoch = live->baseEpoch;
        CoherenceMessage response;
        assert(!c.replayTestOnlyClearReceipt(clear, response));
        assert(c.processClear(pa, 1, clear.h.epoch, clear.h.reqId, 0));
        response.h = clear.h; response.h.type = CoherenceMessageType::ClearResp;
        response.h.srcNode = 0; response.h.dstNode = 1;
        response.b.clearResp.accepted = true;
        c.rememberTestOnlyClearReceipt(clear, response);
        c.stampOuterResponse(response);
        assert(cc::testonly::clearResponseMatches(clear, response));

        CoherenceMessage retire;
        retire.h.type = CoherenceMessageType::OuterFenceReq;
        retire.h.srcNode = 1; retire.h.reqId = 7001;
        retire.b.outerFenceReq = UBOuterFenceReqBody{};
        retire.b.outerFenceReq.fence.stream = read.h.order.stream;
        retire.b.outerFenceReq.fence.cut = read.h.order.seq;
        retire.b.outerFenceReq.terminalEvidence = 1;
        assert(c.processOuterFence(retire)); c.pumpOuterFences();
        assert(c.outerOrderSnapshot().retained == 0);
        // Prove the retired ReadReq lookup really is empty, not just complete.
        auto empty = response; empty.h.order = {};
        c.stampOuterResponse(empty); assert(!empty.h.order.seq);
        for (int capacity : {1, 2, 64}) {
            (void)capacity;
            CoherenceMessage replay;
            assert(c.replayTestOnlyClearReceipt(clear, replay));
            c.stampOuterResponse(replay);
            assert(cc::testonly::clearResponseMatches(clear, replay));
            assert(std::memcmp(&response, &replay, sizeof(response)) == 0);
        }
        auto mustAbort = [&](const std::function<void()> &action) {
            const pid_t pid = fork(); assert(pid >= 0);
            if (!pid) { action(); _exit(0); }
            int status = 0; assert(waitpid(pid, &status, 0) == pid);
            assert(WIFSIGNALED(status) && WTERMSIG(status) == SIGABRT);
        };
        // All architectural/wire identity fields remain strict, including the
        // injection epoch, CPU/context, socket, request id and coherence epoch.
        for (unsigned field = 0; field != 10; ++field) {
            auto bad = clear;
            switch (field) {
              case 0: ++bad.h.order.stream.session; break;
              case 1: ++bad.h.order.stream.cpu; break;
              case 2: ++bad.h.order.stream.context; break;
              case 3: ++bad.h.order.stream.generation; break;
              case 4: ++bad.h.order.seq; break;
              case 5: ++bad.h.srcNode; break;
              case 6: ++bad.h.srcSocket; break;
              case 7: ++bad.h.reqId; break;
              case 8: ++bad.h.epoch; break;
              case 9: cc::order::setInjectionEpoch(bad.h.order, (0x122ULL << 32) | 1); break;
            }
            mustAbort([&] { CoherenceMessage r; c.replayTestOnlyClearReceipt(bad, r); });
        }
        mustAbort([&] {
            UBCCController missing(0, 0, nullptr, 64, 0, 64, 1, 3);
            CoherenceMessage r; missing.replayTestOnlyClearReceipt(clear, r);
        });
        mustAbort([&] {
            setenv("EP_SE_PRIMITIVES", "0", 1);
            CoherenceMessage r; c.replayTestOnlyClearReceipt(clear, r);
        });
        if (gate) setenv("EP_SE_PRIMITIVES", savedGate.c_str(), 1);
        else unsetenv("EP_SE_PRIMITIVES");
        std::fprintf(stderr, "TC262 retired-ReadReq receipt identity and negatives passed\n");
    }
    // Actual wire seam: admission, immutable terminal replay, live accepted and
    // resident custody use the same function as ubio_main's UpgradeReq case.
    {
        UBCCController c(0, 0, nullptr, 64, 0, 64, 1, 3);
        HoldBackstoreHost h;
        CaptureOutbound out;
        c.setHost(&h); c.setOutbound(&out);
        constexpr uint64_t pa = 0x1000c000;
        assert(c.debugSeedResidentForTest(pa, int(MESIState::G_S), 6, 7, false));
        auto req = [&](uint64_t id, uint64_t seq) {
            CoherenceMessage m;
            m.h.type = CoherenceMessageType::UpgradeReq;
            m.h.srcNode = m.h.requesterNode = 2; m.h.srcSocket = 0;
            m.h.homeLinePa = pa; m.h.epoch = 7; m.h.reqId = id;
            m.h.order.stream = {912, 0, 0, 1};
            m.h.order.seq = seq; m.h.order.flags = 2;
            m.b.upgradeReq.desiredPerm = 1;
            m.b.upgradeReq.cause = uint8_t(UBCC_UpgradeCause::LocalStoreUpgrade);
            return m;
        };
        auto wire = [&](const CoherenceMessage &m) {
            CoherenceMessage response; bool has = false;
            assert(handleOuterUpgradeWire(c, 0, 0, m, response, has));
            assert(has); return response;
        };
        assert(c.processOuterUpgradeReq(pa, 1, 7, 101, 1,
            UBCC_UpgradeCause::LocalStoreUpgrade, nullptr, nullptr, 0));
        auto b = req(102, 1);
        assert(wire(b).h.flags == 0); // temp reject retires B, not A
        assert(c.outerOrderCompleted(b));
        assert(c.findOutstanding(pa)->reqId == 101);
        c.removeOutstanding(pa);
        assert(wire(b).h.flags == 0 && !c.findOutstanding(pa));
        auto bad = b; bad.b.upgradeReq.desiredPerm = 0;
        assert(!c.acceptOuterOrder(bad));
        bad = b; bad.h.order.seq++;
        assert(!c.acceptOuterOrder(bad));
        auto fresh = req(103, 2);
        assert(wire(fresh).h.flags == CFLAG_ACCEPTED);
        assert(!c.outerOrderCompleted(fresh));
        assert(wire(fresh).b.upgradeResp.upgradeTargetMask == 2);
        assert(!c.processOuterUpgradeDone(pa, 2, 7, 102, 0));
        assert(!c.processOuterUpgradeDone(pa, 2, 8, 103, 0));
        assert(!c.processOuterUpgradeDone(pa, 2, 7, 103, 1));
        CoherenceMessage fence;
        fence.h.type = CoherenceMessageType::OuterFenceReq;
        fence.h.srcNode = 2; fence.h.srcSocket = 0; fence.h.reqId = 999;
        fence.b.outerFenceReq = UBOuterFenceReqBody{};
        fence.b.outerFenceReq.fence.stream = fresh.h.order.stream;
        fence.b.outerFenceReq.fence.id = 1;
        fence.b.outerFenceReq.fence.cut = 2;
        fence.b.outerFenceReq.terminalEvidence = 1;
        assert(c.processOuterFence(fence));
        c.pumpOuterFences();
        assert(c.outerOrderSnapshot().fences == 1);
        assert(c.processOuterUpgradeDone(pa, 2, 7, 103, 0)); // early Done
        assert(!c.outerOrderCompleted(fresh));
        c.pumpOuterFences();
        assert(c.outerOrderSnapshot().fences == 1);
        assert(c.processInvalidationAck(pa, 1, out.lastInvalidate.h.epoch,
                                       out.lastInvalidate.h.reqId));
        assert(c.outerOrderCompleted(fresh));
        assert(!c.findOutstanding(pa));
        c.pumpOuterFences();
        assert(out.grants.size() == 1);
        c.pumpOuterFences();
        assert(out.grants.size() == 1); // no duplicate spontaneous fence response
        assert(c.processOuterUpgradeDone(pa, 2, 7, 103, 0));
        // Fill custody: repeated wire requests remain deferred and live.
        constexpr uint64_t fill = pa + 64;
        assert(c.debugSeedResidentForTest(fill, int(MESIState::G_S), 4, 7, false));
        c.directory().setFillPending(fill, true);
        auto waiting = req(104, 3); waiting.h.homeLinePa = fill;
        assert(wire(waiting).h.flags == CFLAG_DEFERRED);
        assert(wire(waiting).h.flags == CFLAG_DEFERRED);
        assert(c.ownsOuterUpgradeAttempt(fill, 2, 0, 7, 104));
        assert(!c.outerOrderCompleted(waiting));
        // Resident replay conflicts, restores, and wire retransmission stays
        // DEFERRED. Only after the conflict drains can it become accepted.
        c.directory().setFillPending(fill, false);
        assert(c.processOuterUpgradeReq(fill, 2, 7, 106, 1,
            UBCC_UpgradeCause::LocalStoreUpgrade, nullptr, nullptr, 0));
        c.onBackstoreFillComplete(fill, true, {MESIState::G_S, 4, 7});
        assert(wire(waiting).h.flags == CFLAG_DEFERRED);
        assert(!c.outerOrderCompleted(waiting));
        assert(c.processOuterUpgradeDone(fill, 2, 7, 106, 0));
        assert(wire(waiting).h.flags == CFLAG_ACCEPTED);
        assert(c.processOuterUpgradeDone(fill, 2, 7, 104, 0));
        // Resident notSharer drop uses the original order envelope.
        auto stale = req(107, 5); stale.h.homeLinePa = fill;
        c.directory().setFillPending(fill, true);
        assert(wire(stale).h.flags == CFLAG_DEFERRED);
        c.onBackstoreFillComplete(fill, true, {MESIState::G_I, 0, 9});
        assert(c.outerOrderCompleted(stale));
        assert(!c.ownsOuterUpgradeAttempt(fill, 2, 0, 7, 107));
        assert(wire(stale).h.flags == CFLAG_BUSY);
        // Queue saturation has no custody for a new tuple. It is a terminal
        // temporary reject, never an unowned DEFERRED responsibility.
        auto full = req(108, 6); full.h.homeLinePa = fill;
        c.directory().setFillPending(fill, true);
        for (uint64_t id = 1000; id < 1000 + UBCCController::MAX_PENDING_PER_PA; ++id)
            assert(c.debugEnqueueResidentWaiterTupleForTest(fill,
                ResidentOpKind::Read, 1, 0, 9, id,
                int(UBCCController::ResidentWaitReason::BackstoreFill)));
        assert(wire(full).h.flags == 0);
        assert(!c.ownsOuterUpgradeAttempt(fill, 2, 0, 7, 108));
        assert(c.outerOrderCompleted(full));
        c.directory().setFillPending(fill, false);
        assert(c.debugClearResidentWaitersForTest(fill));
        // notSharer is still BUSY, including after membership changes.
        auto lost = req(105, 4); lost.h.homeLinePa = pa + 128;
        assert(wire(lost).h.flags == CFLAG_BUSY);
        assert(c.outerOrderCompleted(lost));
        assert(c.debugSeedResidentForTest(lost.h.homeLinePa, int(MESIState::G_S), 4, 7, false));
        assert(wire(lost).h.flags == CFLAG_BUSY);
        // Completed rejects still count as arrivals, and compacted rejects
        // cannot be resurrected after their response cache has been retired.
        fence.h.reqId = 1001;
        fence.b.outerFenceReq.fence.id = 2;
        fence.b.outerFenceReq.fence.cut = 6;
        fence.b.outerFenceReq.acceptedCount = 7; // one missing arrival
        fence.b.outerFenceReq.terminalEvidence = 0;
        assert(c.processOuterFence(fence));
        c.pumpOuterFences();
        assert(out.grants.size() == 1);
        auto arrival = req(109, 6); arrival.h.homeLinePa = pa + 256;
        assert(wire(arrival).h.flags == CFLAG_BUSY);
        c.pumpOuterFences();
        assert(out.grants.size() == 2);
        auto retire = fence;
        retire.h.reqId = 1002;
        retire.b.outerFenceReq.fence.id = 0;
        retire.b.outerFenceReq.acceptedCount = 0;
        retire.b.outerFenceReq.terminalEvidence = 1;
        assert(c.processOuterFence(retire));
        c.pumpOuterFences();
        assert(!c.acceptOuterOrder(b));
    }
    {
        UBCCController c(0, 0, nullptr, 64, 128, 64, 1, 3);
        SynchronousUpgradeFillHost host;
        CaptureOutbound out;
        host.controller = &c; c.setHost(&host); c.setOutbound(&out);
        c.setResidentOverflowPolicy(ResidentOverflowPolicy::Spill);
        constexpr uint64_t pa = 0x1000d000;
        assert(c.debugSeedBackstoreForTest(pa, int(MESIState::G_S), 4, 7));
        CoherenceMessage m, response;
        m.h.type = CoherenceMessageType::UpgradeReq;
        m.h.srcNode = m.h.requesterNode = 2; m.h.srcSocket = 0;
        m.h.homeLinePa = pa; m.h.epoch = 7; m.h.reqId = 8001;
        m.h.order.stream = {913, 0, 0, 1}; m.h.order.seq = 1; m.h.order.flags = 2;
        m.b.upgradeReq.desiredPerm = 1;
        bool has = false;
        assert(handleOuterUpgradeWire(c, 0, 0, m, response, has));
        assert(has && response.h.flags == CFLAG_ACCEPTED);
        assert(c.ownsOuterUpgradeAttempt(pa, 2, 0, 7, 8001));
        assert(!c.outerOrderCompleted(m));
        assert(c.processOuterUpgradeDone(pa, 2, 7, 8001, 0));
        assert(c.outerOrderCompleted(m));
    }
    // Two one-way sets make same-set capacity and unrelated-set completion
    // deterministic without adding any directory state.
    ResidentDirConfig cfg;
    cfg.sram_bytes = 4352;
    cfg.bloom_bytes = 128;
    cfg.ways = 1;
    cfg.set_bits = 1;

    UBCCController ubcc(0, 0, nullptr, 64, cfg.bloom_bytes, 0, 1, 3, &cfg);
    HoldBackstoreHost host;
    ubcc.setHost(&host);
    ubcc.setResidentOverflowPolicy(ResidentOverflowPolicy::Spill);

    // A Bloom-positive H64 fill whose initial admission returns RetryableBusy
    // must retry from a later wakeup rather than retaining fillPending forever.
    ResidentDirConfig lookupRetryCfg = cfg;
    lookupRetryCfg.ways = 2;
    UBCCController lookupRetryUbcc(
        0, 0, nullptr, 64, lookupRetryCfg.bloom_bytes, 0, 1, 3,
        &lookupRetryCfg);
    RetryLookupHost retryLookupHost;
    retryLookupHost.controller = &lookupRetryUbcc;
    lookupRetryUbcc.setHost(&retryLookupHost);
    lookupRetryUbcc.setResidentOverflowPolicy(ResidentOverflowPolicy::Spill);
    lookupRetryUbcc.setH64BloomAllMisses(true);
    constexpr uint64_t lookupRetryPa = 0x10000000;
    const auto lookupBusy = lookupRetryUbcc.processOuterRequest(
        lookupRetryPa, UBCC_OuterReqType::GlobalReadUnique, true,
        0, 0, 1, 7);
    assert(static_cast<int>(lookupBusy) == -1);
    assert(retryLookupHost.lookupCount == 1);
    const std::string lookupBusyState =
        lookupRetryUbcc.inspectOffloadLineForTest(lookupRetryPa);
    assert(lookupBusyState.find("\"fill_pending\":true") !=
           std::string::npos);
    assert(lookupBusyState.find("\"resident_waiter_depth\":1") !=
           std::string::npos);
    lookupRetryUbcc.wakeup();
    assert(retryLookupHost.lookupCount == 2);
    const std::string lookupProgressed =
        lookupRetryUbcc.inspectOffloadLineForTest(lookupRetryPa);
    assert(lookupProgressed.find("\"fill_pending\":false") !=
           std::string::npos);
    assert(lookupProgressed.find("\"resident_waiter_depth\":0") !=
           std::string::npos);

    constexpr uint64_t victim = 0x10000000; // home-0 DSM, set 0
    constexpr uint64_t target = 0x10000080; // same set as victim
    constexpr uint64_t unrelated = 0x10000040; // set 1

    assert(ubcc.debugSeedResidentForTest(
        victim, static_cast<int>(MESIState::G_M), 1, 1, true));
    assert(ubcc.debugSeedResidentForTest(
        unrelated, static_cast<int>(MESIState::G_E), 1, 1, false));

    // Start a held eviction, keeping victim pinned so target cannot enter.
    assert(ubcc.debugForceResidentEvictForTest(victim));
    const auto busy = ubcc.processOuterRequest(
        target, UBCC_OuterReqType::GlobalReadUnique, true, 0, 0, 1, 42);
    assert(static_cast<int>(busy) == -1);

    // This completion frees no target-set slot. Before P0, its global replay
    // pop/re-enqueued target forever at the same tick.
    ubcc.onBackstoreWriteAck(unrelated);

    const std::string state = ubcc.inspectOffloadLineForTest(target);
    assert(state.find("\"resident_present\":false") != std::string::npos);
    assert(state.find("\"resident_waiter_depth\":1") != std::string::npos);

    // The held victim is in target's set. Its durable completion removes the
    // victim and must wake target exactly through the matching set-local path.
    ubcc.onBackstoreWriteAck(victim);
    const std::string progressed = ubcc.inspectOffloadLineForTest(target);
    assert(progressed.find("\"resident_present\":true") != std::string::npos);
    assert(progressed.find("\"resident_waiter_depth\":0") != std::string::npos);

    // If a capacity-waiting PA becomes resident before its retained operation
    // completes, the waiter must protect that entry. Victim removal erases the
    // PA's waiter queue and could otherwise lose a writeback payload.
    ResidentDirConfig pinCfg = cfg;
    pinCfg.ways = 2;
    UBCCController pinUbcc(
        0, 0, nullptr, 64, pinCfg.bloom_bytes, 0, 1, 3, &pinCfg);
    pinUbcc.setHost(&host);
    pinUbcc.setResidentOverflowPolicy(ResidentOverflowPolicy::Spill);

    constexpr uint64_t capacityOnly = 0x10000100;
    assert(pinUbcc.debugSeedResidentForTest(
        capacityOnly, static_cast<int>(MESIState::G_I), 0, 7, false));
    assert(pinUbcc.debugEnqueueResidentWaiterForTest(
        capacityOnly,
        static_cast<int>(UBCCController::ResidentWaitReason::Capacity)));
    const std::string capacityState =
        pinUbcc.inspectOffloadLineForTest(capacityOnly);
    assert(capacityState.find("\"resident_waiter_depth\":1") !=
           std::string::npos);
    assert(capacityState.find("\"pinned\":true") != std::string::npos);

    constexpr uint64_t fillDependent = 0x10000140;
    assert(pinUbcc.debugSeedResidentForTest(
        fillDependent, static_cast<int>(MESIState::G_I), 0, 9, false));
    assert(pinUbcc.debugEnqueueResidentWaiterForTest(
        fillDependent,
        static_cast<int>(UBCCController::ResidentWaitReason::BackstoreFill)));
    const std::string fillState =
        pinUbcc.inspectOffloadLineForTest(fillDependent);
    assert(fillState.find("\"resident_waiter_depth\":1") != std::string::npos);
    assert(fillState.find("\"pinned\":true") != std::string::npos);

    // A duplicate retry must drive eviction again. First block target admission
    // with a real resident dependency, then remove that dependency without a
    // capacity completion callback. The retry is deduplicated but must still
    // evict the now-eligible victim and admit the retained target operation.
    ResidentDirConfig retryCfg = cfg;
    UBCCController retryUbcc(
        0, 0, nullptr, 64, retryCfg.bloom_bytes, 0, 1, 3, &retryCfg);
    retryUbcc.setHost(&host);
    retryUbcc.setResidentOverflowPolicy(ResidentOverflowPolicy::Spill);
    constexpr uint64_t retryVictim = 0x10000200;
    constexpr uint64_t retryOtherSet = 0x10000240;
    constexpr uint64_t retryTarget = 0x10000280;
    assert(retryUbcc.debugSeedResidentForTest(
        retryVictim, static_cast<int>(MESIState::G_I), 0, 11, false));
    assert(retryUbcc.debugSeedResidentForTest(
        retryOtherSet, static_cast<int>(MESIState::G_I), 0, 13, false));
    assert(retryUbcc.debugEnqueueResidentWaiterForTest(
        retryVictim,
        static_cast<int>(UBCCController::ResidentWaitReason::BackstoreFill)));
    const auto firstBusy = retryUbcc.processOuterRequest(
        retryTarget, UBCC_OuterReqType::GlobalReadUnique, true, 0, 0, 1, 84);
    assert(static_cast<int>(firstBusy) == -1);
    assert(retryUbcc.inspectOffloadLineForTest(retryTarget).find(
        "\"resident_waiter_depth\":1") != std::string::npos);
    assert(retryUbcc.debugClearResidentWaitersForTest(retryVictim));
    const auto retryResult = retryUbcc.processOuterRequest(
        retryTarget, UBCC_OuterReqType::GlobalReadUnique, true, 0, 0, 1, 84);
    assert(static_cast<int>(retryResult) == -1);
    const std::string retryState =
        retryUbcc.inspectOffloadLineForTest(retryTarget);
    assert(retryState.find("\"resident_present\":true") != std::string::npos);
    assert(retryState.find("\"resident_waiter_depth\":0") !=
           std::string::npos);

    // A retained copy of the operation that produced a grant must retire with
    // its successful Clear. Otherwise replay creates a second grant with the
    // same reqId after the first transaction has already committed.
    ResidentDirConfig commitCfg = cfg;
    commitCfg.ways = 2;
    UBCCController commitUbcc(
        0, 0, nullptr, 64, commitCfg.bloom_bytes, 0, 1, 3, &commitCfg);
    commitUbcc.setHost(&host);
    commitUbcc.setResidentOverflowPolicy(ResidentOverflowPolicy::Spill);
    constexpr uint64_t committedPa = 0x10000300;
    constexpr uint64_t committedReqId = 1234;
    constexpr uint64_t laterReqId = 1235;
    constexpr uint64_t requesterEpoch = 420;
    assert(commitUbcc.debugSeedResidentForTest(
        committedPa, static_cast<int>(MESIState::G_I), 0, 0, false));
    uint64_t clearEpoch = 0;
    uint64_t ownerEpoch = 0;
    const auto grant = commitUbcc.processOuterRequest(
        committedPa, UBCC_OuterReqType::GlobalReadUnique, true,
        0, 0, requesterEpoch, committedReqId,
        nullptr, nullptr, nullptr, nullptr, nullptr,
        &clearEpoch, &ownerEpoch);
    assert(static_cast<int>(grant) != -1);
    assert(clearEpoch == requesterEpoch);
    assert(ownerEpoch == 1);
    assert(commitUbcc.debugEnqueueResidentWaiterTupleForTest(
        committedPa, ResidentOpKind::Read, 0, 0, requesterEpoch, committedReqId,
        static_cast<int>(UBCCController::ResidentWaitReason::Capacity)));
    assert(commitUbcc.debugEnqueueResidentWaiterTupleForTest(
        committedPa, ResidentOpKind::Read, 0, 0, requesterEpoch, laterReqId,
        static_cast<int>(UBCCController::ResidentWaitReason::Capacity)));
    assert(commitUbcc.debugEnqueueResidentWaiterTupleForTest(
        committedPa, ResidentOpKind::Read, 1, 0, requesterEpoch, committedReqId,
        static_cast<int>(UBCCController::ResidentWaitReason::Capacity)));
    assert(commitUbcc.debugEnqueueResidentWaiterTupleForTest(
        committedPa, ResidentOpKind::Read, 0, 1, requesterEpoch, committedReqId,
        static_cast<int>(UBCCController::ResidentWaitReason::Capacity)));
    assert(commitUbcc.debugEnqueueResidentWaiterTupleForTest(
        committedPa, ResidentOpKind::Writeback, 0, -1, requesterEpoch, 0,
        static_cast<int>(UBCCController::ResidentWaitReason::Capacity)));
    // Hold replay so the post-Clear queue directly exposes which tuples were
    // retired instead of immediately consuming the valid successors.
    commitUbcc.directory().setFillPending(committedPa, true);
    assert(commitUbcc.processClear(
        committedPa, 0, clearEpoch, committedReqId));

    const std::string committedState =
        commitUbcc.inspectOffloadLineForTest(committedPa);
    assert(committedState.find("\"resident_waiter_depth\":4") !=
           std::string::npos);
    OutstandingRequest *afterClear = commitUbcc.findOutstanding(committedPa);
    assert(!afterClear || afterClear->reqId != committedReqId);

    // A completed read tuple can be retained in both the normal pending queue
    // and a resident waiter queue. Clear must retire every copy atomically;
    // otherwise replay recreates an uncleared grant with the old reqId.
    UBCCController multiQueueUbcc(
        0, 0, nullptr, 64, commitCfg.bloom_bytes, 0, 1, 3, &commitCfg);
    multiQueueUbcc.setHost(&host);
    constexpr uint64_t multiQueuePa = 0x10000340;
    constexpr uint64_t multiQueueReqId = 1500;
    constexpr uint64_t multiQueueNextReqId = 1502;
    constexpr uint64_t multiQueueEpoch = 12;
    assert(multiQueueUbcc.debugSeedResidentForTest(
        multiQueuePa, static_cast<int>(MESIState::G_I), 0,
        multiQueueEpoch, false));
    uint64_t multiQueueClearEpoch = 0;
    const auto multiQueueGrant = multiQueueUbcc.processOuterRequest(
        multiQueuePa, UBCC_OuterReqType::GlobalReadUnique, true,
        1, 0, multiQueueEpoch, multiQueueReqId,
        nullptr, nullptr, nullptr, nullptr, nullptr,
        &multiQueueClearEpoch, nullptr);
    assert(static_cast<int>(multiQueueGrant) != -1);
    assert(multiQueueUbcc.debugEnqueuePendingRequesterForTest(
        multiQueuePa, 1, 0, false, multiQueueEpoch, multiQueueReqId));
    assert(multiQueueUbcc.debugEnqueueResidentWaiterTupleForTest(
        multiQueuePa, ResidentOpKind::Read, 1, 0, multiQueueEpoch,
        multiQueueReqId,
        static_cast<int>(UBCCController::ResidentWaitReason::Capacity)));
    assert(multiQueueUbcc.processClear(
        multiQueuePa, 1, multiQueueClearEpoch, multiQueueReqId));
    multiQueueUbcc.debugReplayPendingRequestersForTest(multiQueuePa);
    OutstandingRequest *multiQueueOutstanding =
        multiQueueUbcc.findOutstanding(multiQueuePa);
    assert(!multiQueueOutstanding ||
           multiQueueOutstanding->reqId != multiQueueReqId);
    const auto multiQueueSuccessor = multiQueueUbcc.processOuterRequest(
        multiQueuePa, UBCC_OuterReqType::GlobalReadUnique, true,
        1, 0, multiQueueClearEpoch + 1, multiQueueNextReqId);
    assert(static_cast<int>(multiQueueSuccessor) != -1);
    multiQueueOutstanding = multiQueueUbcc.findOutstanding(multiQueuePa);
    assert(multiQueueOutstanding);
    assert(multiQueueOutstanding->reqId == multiQueueNextReqId);

    // TC35: a second socket on the same requester node must not treat a new
    // reqId as an idempotent retry of an older WAITING_CLEAR grant. The exact
    // tuple may retry, while wrong-socket or wrong-reqId requests remain BUSY
    // and cannot alter the original outstanding transaction.
    UBCCController tupleUbcc(
        0, 1, nullptr, 64, commitCfg.bloom_bytes, 0, 2, 3, &commitCfg);
    tupleUbcc.setHost(&host);
    tupleUbcc.setResidentOverflowPolicy(ResidentOverflowPolicy::Spill);
    constexpr uint64_t tuplePa = 0x18000380;
    constexpr uint64_t tupleReqId = (1ULL << 56) | 0x4f;
    constexpr uint64_t tupleNextReqId = tupleReqId + 1;
    constexpr uint64_t tupleBaseEpoch = 77;
    assert(tupleUbcc.debugSeedResidentForTest(
        tuplePa, static_cast<int>(MESIState::G_I), 0, 0, false));
    uint64_t tupleClearEpoch = 0;
    const auto tupleGrant = tupleUbcc.processOuterRequest(
        tuplePa, UBCC_OuterReqType::GlobalReadShared, false,
        1, 0, tupleBaseEpoch, tupleReqId,
        nullptr, nullptr, nullptr, nullptr, nullptr,
        &tupleClearEpoch, nullptr);
    assert(static_cast<int>(tupleGrant) != -1);
    OutstandingRequest *tupleOutstanding = tupleUbcc.findOutstanding(tuplePa);
    assert(tupleOutstanding);
    assert(tupleOutstanding->stage == OpStage::WAITING_CLEAR);
    assert(tupleOutstanding->requesterSocket == 0);
    assert(tupleOutstanding->reqId == tupleReqId);
    assert(tupleUbcc.directory().pinned(tuplePa));
    const auto exactTupleRetry = tupleUbcc.processOuterRequest(
        tuplePa, UBCC_OuterReqType::GlobalReadShared, false,
        1, 0, tupleBaseEpoch, tupleReqId);
    assert(static_cast<int>(exactTupleRetry) == static_cast<int>(tupleGrant));
    const auto wrongSocketRetry = tupleUbcc.processOuterRequest(
        tuplePa, UBCC_OuterReqType::GlobalReadShared, false,
        1, 1, tupleBaseEpoch, tupleNextReqId);
    assert(static_cast<int>(wrongSocketRetry) == -1);
    const auto wrongReqIdRetry = tupleUbcc.processOuterRequest(
        tuplePa, UBCC_OuterReqType::GlobalReadShared, false,
        1, 0, tupleBaseEpoch, tupleNextReqId);
    assert(static_cast<int>(wrongReqIdRetry) == -1);
    tupleOutstanding = tupleUbcc.findOutstanding(tuplePa);
    assert(tupleOutstanding);
    assert(tupleOutstanding->requesterSocket == 0);
    assert(tupleOutstanding->reqId == tupleReqId);
    assert(!tupleUbcc.processClear(
        tuplePa, 1, tupleClearEpoch - 1, tupleNextReqId));
    tupleOutstanding = tupleUbcc.findOutstanding(tuplePa);
    assert(tupleOutstanding);
    assert(tupleOutstanding->reqId == tupleReqId);
    assert(tupleUbcc.processClear(
        tuplePa, 1, tupleClearEpoch, tupleReqId));
    assert(!tupleUbcc.directory().pinned(tuplePa));

    // A live WAITING_CLEAR entry must not be selectable as a capacity victim.
    UBCCController grantPinUbcc(
        0, 0, nullptr, 64, commitCfg.bloom_bytes, 0, 1, 3, &commitCfg);
    grantPinUbcc.setHost(&host);
    constexpr uint64_t pinnedPa = 0x10000360;
    uint64_t otherPa = pinnedPa + 64;
    while (!grantPinUbcc.directory().sameSet(pinnedPa, otherPa))
        otherPa += 64;
    assert(grantPinUbcc.debugSeedResidentForTest(
        pinnedPa, static_cast<int>(MESIState::G_I), 0, 1, false));
    assert(grantPinUbcc.debugSeedResidentForTest(
        otherPa, static_cast<int>(MESIState::G_I), 0, 1, false));
    OutstandingRequest *pinnedGrant = grantPinUbcc.createOutstanding(
        pinnedPa, OpType::GRANT_HANDSHAKE, 1, -1, 0);
    assert(pinnedGrant);
    pinnedGrant->stage = OpStage::WAITING_CLEAR;
    pinnedGrant->reqId = 1700;
    assert(grantPinUbcc.directory().pinned(pinnedPa));
    uint64_t pickedPa = 0;
    DirEntry pickedEntry;
    if (grantPinUbcc.directory().pickVictim(otherPa, pickedPa, pickedEntry))
        assert(pickedPa != pinnedPa);
    grantPinUbcc.removeOutstanding(pinnedPa);
    assert(!grantPinUbcc.directory().pinned(pinnedPa));

    // A delayed eviction completion belongs to the metadata generation that
    // launched it. If the same PA has since advanced and acquired a new live
    // grant, the old write/delete ack must not remove the current entry.
    UBCCController staleAckUbcc(
        0, 0, nullptr, 64, commitCfg.bloom_bytes, 0, 1, 3, &commitCfg);
    staleAckUbcc.setHost(&host);
    staleAckUbcc.setResidentOverflowPolicy(ResidentOverflowPolicy::Spill);
    constexpr uint64_t staleWritePa = 0x100003a0;
    constexpr uint64_t staleDeletePa = 0x100003e0;
    assert(staleAckUbcc.debugSeedResidentForTest(
        staleWritePa, static_cast<int>(MESIState::G_S), 1ULL << 1, 20, true));
    assert(staleAckUbcc.debugForceResidentEvictForTest(staleWritePa));
    DirEntry advancedWrite;
    assert(staleAckUbcc.directory().lookup(staleWritePa, advancedWrite));
    advancedWrite.epoch = 21;
    advancedWrite.state = MESIState::G_S;
    advancedWrite.sharersMask = 1ULL << 1;
    staleAckUbcc.directory().update(staleWritePa, advancedWrite);
    OutstandingRequest *liveWrite = staleAckUbcc.createOutstanding(
        staleWritePa, OpType::GRANT_HANDSHAKE, 1, -1, 0);
    assert(liveWrite);
    liveWrite->stage = OpStage::WAITING_CLEAR;
    liveWrite->baseEpoch = 21;
    liveWrite->reqId = 1800;
    staleAckUbcc.onBackstoreWriteAck(staleWritePa, 20);
    assert(staleAckUbcc.directory().lookup(staleWritePa, advancedWrite));
    assert(staleAckUbcc.findOutstanding(staleWritePa));

    assert(staleAckUbcc.debugSeedResidentForTest(
        staleDeletePa, static_cast<int>(MESIState::G_I), 0, 30, true));
    assert(staleAckUbcc.debugForceResidentEvictForTest(staleDeletePa));
    DirEntry advancedDelete;
    assert(staleAckUbcc.directory().lookup(staleDeletePa, advancedDelete));
    advancedDelete.epoch = 31;
    advancedDelete.state = MESIState::G_I;
    staleAckUbcc.directory().update(staleDeletePa, advancedDelete);
    OutstandingRequest *liveDelete = staleAckUbcc.createOutstanding(
        staleDeletePa, OpType::GRANT_HANDSHAKE, 1, -1, 0);
    assert(liveDelete);
    liveDelete->stage = OpStage::WAITING_CLEAR;
    liveDelete->baseEpoch = 31;
    liveDelete->reqId = 1801;
    staleAckUbcc.onBackstoreDeleteAck(staleDeletePa, true, 30);
    assert(staleAckUbcc.directory().lookup(staleDeletePa, advancedDelete));
    assert(staleAckUbcc.findOutstanding(staleDeletePa));

    // A historical accepted tombstone must not mask a newly recreated exact
    // live grant tuple. The matching Clear commits the live WAITING_CLEAR
    // outstanding first; otherwise the tombstone replay leaves a ghost grant.
    UBCCController liveOverTombstoneUbcc(
        0, 0, nullptr, 64, commitCfg.bloom_bytes, 0, 1, 3, &commitCfg);
    liveOverTombstoneUbcc.setHost(&host);
    constexpr uint64_t liveOverTombstonePa = 0x10000380;
    constexpr uint64_t liveOverTombstoneReqId = 1750;
    constexpr uint64_t liveOverTombstoneBaseEpoch = 10;
    assert(liveOverTombstoneUbcc.debugSeedResidentForTest(
        liveOverTombstonePa, static_cast<int>(MESIState::G_I), 0,
        liveOverTombstoneBaseEpoch, false));
    uint64_t historicalClearEpoch = 0;
    const auto historicalGrant = liveOverTombstoneUbcc.processOuterRequest(
        liveOverTombstonePa, UBCC_OuterReqType::GlobalReadShared, false,
        1, 0, liveOverTombstoneBaseEpoch, liveOverTombstoneReqId,
        nullptr, nullptr, nullptr, nullptr, nullptr,
        &historicalClearEpoch, nullptr);
    assert(static_cast<int>(historicalGrant) != -1);
    assert(liveOverTombstoneUbcc.processClear(
        liveOverTombstonePa, 1, historicalClearEpoch,
        liveOverTombstoneReqId));
    assert(!liveOverTombstoneUbcc.findOutstanding(liveOverTombstonePa));

    OutstandingRequest *recreated = liveOverTombstoneUbcc.createOutstanding(
        liveOverTombstonePa, OpType::GRANT_HANDSHAKE, 1, -1, 0);
    assert(recreated);
    recreated->baseEpoch = historicalClearEpoch;
    recreated->reservedEpoch = 12;
    recreated->reqId = liveOverTombstoneReqId;
    recreated->stage = OpStage::WAITING_CLEAR;
    recreated->intendedState = MESIState::G_S;
    recreated->intendedSharersMask = 1ULL << 1;
    recreated->intendedOwnerNode = -1;
    recreated->intendedDirty = false;
    assert(liveOverTombstoneUbcc.processClear(
        liveOverTombstonePa, 1, historicalClearEpoch,
        liveOverTombstoneReqId));
    assert(!liveOverTombstoneUbcc.findOutstanding(liveOverTombstonePa));

    // TC98/TC246: queued shared reads retain their handshake until Clear.
    // A delayed duplicate of that completed tuple must not enter the pending
    // queue while another requester owns the PA, then resurrect after the
    // blocker retires as a second grant that the requester will never Clear.
    UBCCController batchCompletedIdentityUbcc(
        0, 0, nullptr, 64, commitCfg.bloom_bytes, 0, 1, 3, &commitCfg);
    batchCompletedIdentityUbcc.setHost(&host);
    CaptureOutbound batchCompletedOutbound;
    batchCompletedIdentityUbcc.setOutbound(&batchCompletedOutbound);
    batchCompletedIdentityUbcc.setBatchRsEnabled(true);
    constexpr uint64_t batchCompletedPa = 0x100003a0;
    constexpr uint64_t batchCompletedReqId = 1760;
    constexpr uint64_t batchOriginalEpoch = 4;
    constexpr uint64_t batchCommittedEpoch = 20;
    assert(batchCompletedIdentityUbcc.debugSeedResidentForTest(
        batchCompletedPa, static_cast<int>(MESIState::G_S), 1ULL << 0,
        batchCommittedEpoch, false));
    assert(batchCompletedIdentityUbcc.debugEnqueuePendingRequesterForTest(
        batchCompletedPa, 2, 0, true,
        batchOriginalEpoch, batchCompletedReqId));
    batchCompletedIdentityUbcc.debugReplayPendingRequestersForTest(
        batchCompletedPa);
    assert(batchCompletedOutbound.grants.size() == 1);
    assert(batchCompletedOutbound.grants[0].h.reqId == batchCompletedReqId);
    OutstandingRequest *batchLive =
        batchCompletedIdentityUbcc.findOutstanding(batchCompletedPa);
    assert(batchLive && batchLive->stage == OpStage::WAITING_CLEAR);
    assert(batchLive->baseEpoch == batchCommittedEpoch);
    assert(batchCompletedIdentityUbcc.directory().pinned(batchCompletedPa));
    DirEntry batchBeforeClear;
    assert(batchCompletedIdentityUbcc.directory().lookup(
        batchCompletedPa, batchBeforeClear));
    assert(batchBeforeClear.epoch == batchCommittedEpoch);
    // Delay the FIRST Clear beyond the former early tombstone lifetime.
    cc::Tick delayedClearTick = 20000001;
    cc::setUbioTickSource(&delayedClearTick);
    assert(!batchCompletedIdentityUbcc.processClear(
        batchCompletedPa, 1, batchCommittedEpoch, batchCompletedReqId));
    assert(!batchCompletedIdentityUbcc.processClear(
        batchCompletedPa, 2, batchCommittedEpoch, batchCompletedReqId + 1));
    assert(batchCompletedIdentityUbcc.findOutstanding(batchCompletedPa) == batchLive);
    assert(batchCompletedIdentityUbcc.processClear(
        batchCompletedPa, 2, batchCommittedEpoch, batchCompletedReqId));
    assert(!batchCompletedIdentityUbcc.findOutstanding(batchCompletedPa));
    DirEntry batchAfterCommit;
    assert(batchCompletedIdentityUbcc.directory().lookup(
        batchCompletedPa, batchAfterCommit));
    const uint64_t batchEpochAfterCommit = batchAfterCommit.epoch;
    assert(batchEpochAfterCommit == batchCommittedEpoch + 1);
    // Duplicate Clear is acknowledged without another commit.
    assert(batchCompletedIdentityUbcc.processClear(
        batchCompletedPa, 2, batchCommittedEpoch, batchCompletedReqId));

    OutstandingRequest *batchBlocker =
        batchCompletedIdentityUbcc.createOutstanding(
            batchCompletedPa, OpType::INVALIDATE, 3, -1, 1);
    assert(batchBlocker);
    batchBlocker->stage = OpStage::WAITING_TARGET_RESP;
    assert(static_cast<int>(batchCompletedIdentityUbcc.processOuterRequest(
        batchCompletedPa, UBCC_OuterReqType::GlobalReadShared, false,
        2, 0, batchOriginalEpoch, batchCompletedReqId)) == -1);

    batchCompletedIdentityUbcc.removeOutstanding(batchCompletedPa);
    batchCompletedIdentityUbcc.debugReplayPendingRequestersForTest(
        batchCompletedPa);
    assert(batchCompletedOutbound.grants.size() == 1);
    assert(!batchCompletedIdentityUbcc.findOutstanding(batchCompletedPa));
    DirEntry batchAfterDuplicate;
    assert(batchCompletedIdentityUbcc.directory().lookup(
        batchCompletedPa, batchAfterDuplicate));
    assert(batchAfterDuplicate.epoch == batchEpochAfterCommit);
    cc::setUbioTickSource(nullptr);

    // TC134 regression: a normal spill-policy writeback is neither an
    // eviction nor an async directory sweep. Its durable ack must still clear
    // wbPending and replay readers retained behind metadata persistence.
    UBCCController ordinaryWritebackUbcc(
        0, 0, nullptr, 64, commitCfg.bloom_bytes, 0, 1, 3, &commitCfg);
    ordinaryWritebackUbcc.setHost(&host);
    CaptureOutbound ordinaryWritebackOutbound;
    ordinaryWritebackUbcc.setOutbound(&ordinaryWritebackOutbound);
    ordinaryWritebackUbcc.setResidentOverflowPolicy(
        ResidentOverflowPolicy::Spill);
    constexpr uint64_t ordinaryWritebackPa = 0x100003b0;
    constexpr uint64_t ordinaryWritebackEpoch = 41;
    constexpr uint64_t ordinaryReadReqId = 1770;
    assert(ordinaryWritebackUbcc.debugSeedResidentForTest(
        ordinaryWritebackPa, static_cast<int>(MESIState::G_M), 1ULL << 0,
        ordinaryWritebackEpoch, false));
    uint8_t ordinaryPayload[64];
    std::memset(ordinaryPayload, 0xa5, sizeof(ordinaryPayload));
    assert(ordinaryWritebackUbcc.processWritebackWithData(
        ordinaryWritebackPa, 0, ordinaryWritebackEpoch, false,
        ordinaryPayload));
    assert(ordinaryWritebackUbcc.directory().wbPending(ordinaryWritebackPa));
    assert(static_cast<int>(ordinaryWritebackUbcc.processOuterRequest(
        ordinaryWritebackPa, UBCC_OuterReqType::GlobalReadShared, false,
        1, 0, ordinaryWritebackEpoch + 1, ordinaryReadReqId)) == -1);
    assert(ordinaryWritebackOutbound.grants.empty());
    ordinaryWritebackUbcc.onBackstoreWriteAck(
        ordinaryWritebackPa, ordinaryWritebackEpoch);
    assert(!ordinaryWritebackUbcc.directory().wbPending(ordinaryWritebackPa));
    OutstandingRequest *ordinaryRead =
        ordinaryWritebackUbcc.findOutstanding(ordinaryWritebackPa);
    assert(ordinaryRead);
    assert(ordinaryRead->reqId == ordinaryReadReqId);
    assert(ordinaryRead->stage == OpStage::WAITING_CLEAR);
    assert(ordinaryWritebackOutbound.grants.size() == 1);

    // A queued ReadReq keeps its requester reqId but is replayed against the
    // post-Clear epoch. After that replay commits, a delayed copy of the
    // original pre-rebase ReadReq must hit the accepted reqId tombstone. It
    // must not recreate an uncleared GRANT_HANDSHAKE that blocks the next reqId.
    UBCCController rebasedUbcc(
        0, 0, nullptr, 64, commitCfg.bloom_bytes, 0, 1, 3, &commitCfg);
    rebasedUbcc.setHost(&host);
    rebasedUbcc.setBatchRsEnabled(false);
    constexpr uint64_t rebasedPa = 0x100003c0;
    constexpr uint64_t headReqId = 2000;
    constexpr uint64_t queuedReqId = 3000;
    constexpr uint64_t successorReqId = 3002;
    constexpr uint64_t initialEpoch = 10;
    constexpr uint64_t queuedOriginalEpoch = 7;
    assert(rebasedUbcc.debugSeedResidentForTest(
        rebasedPa, static_cast<int>(MESIState::G_I), 0, initialEpoch, false));
    uint64_t headClearEpoch = 0;
    const auto headGrant = rebasedUbcc.processOuterRequest(
        rebasedPa, UBCC_OuterReqType::GlobalReadShared, false,
        0, 0, initialEpoch, headReqId,
        nullptr, nullptr, nullptr, nullptr, nullptr,
        &headClearEpoch, nullptr);
    assert(static_cast<int>(headGrant) != -1);
    assert(static_cast<int>(rebasedUbcc.processOuterRequest(
        rebasedPa, UBCC_OuterReqType::GlobalReadShared, false,
        1, 0, queuedOriginalEpoch, queuedReqId)) == -1);
    assert(rebasedUbcc.processClear(
        rebasedPa, 0, headClearEpoch, headReqId));
    OutstandingRequest *rebasedOutstanding =
        rebasedUbcc.findOutstanding(rebasedPa);
    assert(rebasedOutstanding);
    assert(rebasedOutstanding->reqId == queuedReqId);
    const uint64_t rebasedClearEpoch = rebasedOutstanding->baseEpoch;
    assert(rebasedClearEpoch != queuedOriginalEpoch);
    assert(rebasedUbcc.processClear(
        rebasedPa, 1, rebasedClearEpoch, queuedReqId));
    assert(!rebasedUbcc.findOutstanding(rebasedPa));
    assert(static_cast<int>(rebasedUbcc.processOuterRequest(
        rebasedPa, UBCC_OuterReqType::GlobalReadShared, false,
        1, 0, queuedOriginalEpoch, queuedReqId)) == -1);
    assert(!rebasedUbcc.findOutstanding(rebasedPa));
    const auto successorGrant = rebasedUbcc.processOuterRequest(
        rebasedPa, UBCC_OuterReqType::GlobalReadShared, false,
        1, 0, rebasedClearEpoch + 1, successorReqId);
    assert(static_cast<int>(successorGrant) != -1);
    rebasedOutstanding = rebasedUbcc.findOutstanding(rebasedPa);
    assert(rebasedOutstanding);
    assert(rebasedOutstanding->reqId == successorReqId);

    // Clear-completed identity protection outlives the short ClearAck
    // tombstone. A very late ReadReq duplicate must still be suppressed while
    // a newer request for the same PA remains valid.
    rebasedUbcc.wakeup();
    assert(static_cast<int>(rebasedUbcc.processOuterRequest(
        rebasedPa, UBCC_OuterReqType::GlobalReadShared, false,
        1, 0, queuedOriginalEpoch, queuedReqId)) == -1);
    rebasedOutstanding = rebasedUbcc.findOutstanding(rebasedPa);
    assert(rebasedOutstanding);
    assert(rebasedOutstanding->reqId == successorReqId);

    // A normal dirty writeback can race a naive capacity recall after the
    // owner has already dropped its cache line. The matching data-bearing
    // writeback must complete the recall instead of being rejected as BUSY.
    ResidentDirConfig mergeCfg = cfg;
    mergeCfg.bloom_bytes = 0;
    UBCCController mergeUbcc(
        0, 0, nullptr, 64, 0, 0, 1, 3, &mergeCfg);
    HoldBackstoreHost mergeHost;
    CaptureOutbound outbound;
    mergeUbcc.setHost(&mergeHost);
    mergeUbcc.setOutbound(&outbound);
    mergeUbcc.setResidentOverflowPolicy(ResidentOverflowPolicy::NaiveEvict);
    constexpr uint64_t mergePa = 0x10000400;
    constexpr uint64_t mergeTarget = 0x10000480;
    constexpr uint64_t mergeEpoch = 7;
    assert(mergeUbcc.debugSeedResidentForTest(
        mergePa, static_cast<int>(MESIState::G_M), 1ULL << 1,
        mergeEpoch, true));
    const auto mergeBlocked = mergeUbcc.processOuterRequest(
        mergeTarget, UBCC_OuterReqType::GlobalReadUnique, true,
        0, 0, 1, 99);
    assert(static_cast<int>(mergeBlocked) == -1);
    assert(outbound.recallCount == 1);
    uint8_t payload[64];
    std::memset(payload, 0x5a, sizeof(payload));
    assert(mergeUbcc.processWritebackWithData(
        mergePa, 1, mergeEpoch, false, payload));
    assert(mergeHost.lastWritePa == mergePa);
    assert(std::memcmp(mergeHost.lastWriteData, payload, sizeof(payload)) == 0);
    assert(mergeUbcc.findOutstanding(mergePa) == nullptr);
    const std::string mergedState =
        mergeUbcc.inspectOffloadLineForTest(mergePa);
    assert(mergedState.find("\"resident_present\":false") !=
           std::string::npos);

    // The same race exists for a normal demand-read recall. A matching dirty
    // writeback is the recall payload and must produce a RecallBuffer grant,
    // not be rejected as BUSY and later replaced with zero-filled HomeMemory.
    UBCCController demandMergeUbcc(
        0, 0, nullptr, 64, 0, 0, 1, 3, &mergeCfg);
    CaptureOutbound demandOutbound;
    demandMergeUbcc.setOutbound(&demandOutbound);
    constexpr uint64_t demandMergePa = 0x100004c0;
    constexpr uint64_t demandMergeEpoch = 11;
    constexpr uint64_t demandMergeReqId = 1234;
    assert(demandMergeUbcc.debugSeedResidentForTest(
        demandMergePa, static_cast<int>(MESIState::G_M), 1ULL << 1,
        demandMergeEpoch, true));
    assert(static_cast<int>(demandMergeUbcc.processOuterRequest(
        demandMergePa, UBCC_OuterReqType::GlobalReadShared, false,
        2, 0, 1, demandMergeReqId)) == -1);
    assert(demandOutbound.recallCount == 1);
    // Failed wire ACK and malformed data claims cannot retire the barrier,
    // increment completion counters, or send a grant (including dirty reads).
    const auto recallId = demandOutbound.lastRecall.h.reqId;
    assert(!demandMergeUbcc.processRecallResponse(
        demandMergePa, 1, false, demandMergeEpoch, recallId, nullptr, false));
    assert(!demandMergeUbcc.processRecallResponse(
        demandMergePa, 1, true, demandMergeEpoch, recallId, nullptr, true));
    assert(demandMergeUbcc.findOutstanding(demandMergePa)->opType == OpType::RECALL);
    assert(!demandMergeUbcc.findOutstanding(demandMergePa)->recallBarrierDone);
    assert(demandMergeUbcc.getRecallResponseCount() == 0);
    assert(demandOutbound.grants.empty());
    uint8_t demandPayload[64];
    std::memset(demandPayload, 0x6b, sizeof(demandPayload));
    assert(demandMergeUbcc.processWritebackWithData(
        demandMergePa, 1, demandMergeEpoch, false, demandPayload));
    assert(demandOutbound.grants.size() == 1);
    const CoherenceMessage &demandGrant = demandOutbound.grants.front();
    assert((demandGrant.h.flags & static_cast<uint32_t>(CFLAG_HAS_DATA)) != 0);
    assert(demandGrant.b.readResp.dataSource ==
           static_cast<int8_t>(GrantDataSource::RecallBuffer));
    assert(std::memcmp(demandGrant.b.readResp.grantData, demandPayload,
                       sizeof(demandPayload)) == 0);
    const OutstandingRequest *demandOutstanding =
        demandMergeUbcc.findOutstanding(demandMergePa);
    assert(demandOutstanding);
    assert(demandOutstanding->opType == OpType::GRANT_HANDSHAKE);
    assert(demandOutstanding->dataValid);

    // A naive dirty-victim recall can release only one way for several
    // different PAs waiting on the same set. The first replayed PA installs a
    // grant-handshake entry and pins that way. Its Clear must wake the next
    // same-set capacity waiter after removing the pin.
    ResidentDirConfig clearWakeCfg = cfg;
    clearWakeCfg.bloom_bytes = 0;
    UBCCController clearWakeUbcc(
        0, 0, nullptr, 64, 0, 0, 1, 3, &clearWakeCfg);
    HoldBackstoreHost clearWakeHost;
    CaptureOutbound clearWakeOutbound;
    clearWakeUbcc.setHost(&clearWakeHost);
    clearWakeUbcc.setOutbound(&clearWakeOutbound);
    clearWakeUbcc.setResidentOverflowPolicy(
        ResidentOverflowPolicy::NaiveEvict);

    constexpr uint64_t clearWakeVictim = 0x10000500;
    constexpr uint64_t clearWakeFirst = 0x10000580;
    constexpr uint64_t clearWakeSecond = 0x10000600;
    constexpr uint64_t clearWakeVictimEpoch = 7;
    constexpr uint64_t clearWakeBaseEpoch = 33;
    constexpr uint64_t clearWakeFirstReqId = 1001;
    constexpr uint64_t clearWakeSecondReqId = 1002;
    assert(clearWakeUbcc.debugSeedResidentForTest(
        clearWakeVictim, static_cast<int>(MESIState::G_M), 1ULL << 2,
        clearWakeVictimEpoch, true));

    assert(static_cast<int>(clearWakeUbcc.processOuterRequest(
        clearWakeFirst, UBCC_OuterReqType::GlobalReadShared, false,
        0, 0, clearWakeBaseEpoch, clearWakeFirstReqId)) == -1);
    assert(static_cast<int>(clearWakeUbcc.processOuterRequest(
        clearWakeSecond, UBCC_OuterReqType::GlobalReadShared, false,
        1, 0, clearWakeBaseEpoch, clearWakeSecondReqId)) == -1);
    assert(clearWakeOutbound.recallCount == 1);
    assert(clearWakeOutbound.lastRecall.h.homeLinePa == clearWakeVictim);

    // The fixed outbound admission can transiently reject a capacity replay
    // push. The existing GRANT_HANDSHAKE must retain the exact tuple and retry
    // from bounded outstanding state, without adding another PA queue.
    clearWakeOutbound.rejectedGrantPushes = 1;
    DataBlock capacityRecallData(64);
    std::memset(capacityRecallData.data, 0x93, 64);
    assert(clearWakeUbcc.processRecallResponse(
        clearWakeVictim, 2, true, clearWakeVictimEpoch,
        clearWakeVictimEpoch, &capacityRecallData));
    assert(clearWakeOutbound.grantPushAttempts == 1);
    assert(clearWakeOutbound.grants.empty());
    OutstandingRequest *retryGrant =
        clearWakeUbcc.findOutstanding(clearWakeFirst);
    assert(retryGrant);
    assert(retryGrant->opType == OpType::GRANT_HANDSHAKE);
    assert(retryGrant->stage == OpStage::WAITING_CLEAR);
    assert(retryGrant->replayArmed);
    clearWakeUbcc.wakeup();
    assert(clearWakeOutbound.grantPushAttempts == 2);
    assert(clearWakeOutbound.grants.size() == 1);
    assert(clearWakeOutbound.grants[0].h.homeLinePa == clearWakeFirst);
    assert(clearWakeOutbound.grants[0].h.reqId == clearWakeFirstReqId);
    assert(clearWakeUbcc.inspectOffloadLineForTest(clearWakeSecond).find(
        "\"resident_waiter_depth\":1") != std::string::npos);

    assert(clearWakeUbcc.processClear(
        clearWakeFirst, 0,
        clearWakeOutbound.grants[0].b.readResp.authEpoch,
        clearWakeFirstReqId));
    assert(clearWakeOutbound.invalidateCount == 1);
    assert(clearWakeOutbound.lastInvalidate.h.homeLinePa == clearWakeFirst);
    assert(clearWakeUbcc.processInvalidationAck(
        clearWakeFirst, 0,
        clearWakeOutbound.lastInvalidate.h.epoch,
        clearWakeOutbound.lastInvalidate.h.reqId));
    assert(clearWakeOutbound.grants.size() == 2);
    assert(clearWakeOutbound.grants[1].h.homeLinePa == clearWakeSecond);
    assert(clearWakeOutbound.grants[1].h.reqId == clearWakeSecondReqId);
    assert(clearWakeUbcc.inspectOffloadLineForTest(clearWakeSecond).find(
        "\"resident_waiter_depth\":0") != std::string::npos);
    assert(clearWakeUbcc.processClear(
        clearWakeSecond, 1,
        clearWakeOutbound.grants[1].b.readResp.authEpoch,
        clearWakeSecondReqId));

    // UpgradeDone also removes an outstanding pin. A different PA waiting on
    // the same one-way set must be retried when that transition completes.
    UBCCController upgradeWakeUbcc(
        0, 0, nullptr, 64, 0, 0, 1, 3, &clearWakeCfg);
    HoldBackstoreHost upgradeWakeHost;
    CaptureOutbound upgradeWakeOutbound;
    upgradeWakeUbcc.setHost(&upgradeWakeHost);
    upgradeWakeUbcc.setOutbound(&upgradeWakeOutbound);
    upgradeWakeUbcc.setResidentOverflowPolicy(
        ResidentOverflowPolicy::NaiveEvict);
    constexpr uint64_t upgradeWakeVictim = 0x10000700;
    constexpr uint64_t upgradeWakeTarget = 0x10000780;
    constexpr uint64_t upgradeWakeEpoch = 7;
    constexpr uint64_t upgradeWakeReqId = 2001;
    constexpr uint64_t upgradeWakeTargetReqId = 2002;
    assert(upgradeWakeUbcc.debugSeedResidentForTest(
        upgradeWakeVictim, static_cast<int>(MESIState::G_S), 1ULL << 2,
        upgradeWakeEpoch, false));
    assert(upgradeWakeUbcc.processOuterUpgradeReq(
        upgradeWakeVictim, 2, upgradeWakeEpoch, upgradeWakeReqId, 1,
        UBCC_UpgradeCause::LocalStoreUpgrade));
    OutstandingRequest *upgradeWakeOutstanding =
        upgradeWakeUbcc.findOutstanding(upgradeWakeVictim);
    assert(upgradeWakeOutstanding);
    const uint64_t upgradeWakeReservedEpoch =
        upgradeWakeOutstanding->reservedEpoch;
    assert(static_cast<int>(upgradeWakeUbcc.processOuterRequest(
        upgradeWakeTarget, UBCC_OuterReqType::GlobalReadShared, false,
        1, 0, 1, upgradeWakeTargetReqId)) == -1);
    assert(upgradeWakeOutbound.recallCount == 0);

    assert(!upgradeWakeUbcc.processOuterUpgradeDone(
        upgradeWakeVictim, 2, upgradeWakeEpoch - 1,
        upgradeWakeReqId));
    assert(!upgradeWakeUbcc.processOuterUpgradeDone(
        upgradeWakeVictim, 2, upgradeWakeEpoch,
        upgradeWakeReqId + 1));
    upgradeWakeOutstanding =
        upgradeWakeUbcc.findOutstanding(upgradeWakeVictim);
    assert(upgradeWakeOutstanding);
    assert(!upgradeWakeOutstanding->upgradeDoneArrived);
    assert(upgradeWakeUbcc.processOuterUpgradeDone(
        upgradeWakeVictim, 2, upgradeWakeEpoch, upgradeWakeReqId));
    assert(upgradeWakeOutbound.recallCount == 1);
    assert(upgradeWakeOutbound.lastRecall.h.homeLinePa == upgradeWakeVictim);
    assert(upgradeWakeUbcc.processRecallResponse(
        upgradeWakeVictim, 2, true,
        upgradeWakeOutbound.lastRecall.h.epoch,
        upgradeWakeOutbound.lastRecall.h.reqId, &capacityRecallData));
    assert(upgradeWakeOutbound.grants.size() == 1);
    assert(upgradeWakeOutbound.grants[0].h.homeLinePa == upgradeWakeTarget);
    assert(upgradeWakeOutbound.grants[0].h.reqId == upgradeWakeTargetReqId);
    assert(upgradeWakeUbcc.processClear(
        upgradeWakeTarget, 1,
        upgradeWakeOutbound.grants[0].b.readResp.authEpoch,
        upgradeWakeTargetReqId));

    // The final invalidation ack sends UpgradeAckNotify through an outbound
    // interface that may synchronously re-enter UpgradeDone. The outer ack
    // handler must not dereference or commit the retired outstanding again.
    UBCCController reentrantUbcc(
        0, 0, nullptr, 64, 0, 0, 1, 3, &clearWakeCfg);
    HoldBackstoreHost reentrantHost;
    CaptureOutbound reentrantOutbound;
    reentrantUbcc.setHost(&reentrantHost);
    reentrantUbcc.setOutbound(&reentrantOutbound);
    constexpr uint64_t reentrantPa = 0x10000800;
    constexpr uint64_t reentrantEpoch = 71;
    constexpr uint64_t reentrantReqId = 3001;
    assert(reentrantUbcc.debugSeedResidentForTest(
        reentrantPa, static_cast<int>(MESIState::G_S),
        (1ULL << 1) | (1ULL << 2), reentrantEpoch, false));
    assert(reentrantUbcc.processOuterUpgradeReq(
        reentrantPa, 2, reentrantEpoch, reentrantReqId, 1,
        UBCC_UpgradeCause::LocalStoreUpgrade));
    assert(reentrantOutbound.invalidateCount == 1);
    bool reentrantDone = false;
    reentrantOutbound.onUpgradeAck = [&](const CoherenceMessage &msg) {
        reentrantDone = reentrantUbcc.processOuterUpgradeDone(
            msg.h.homeLinePa, msg.h.requesterNode,
            reentrantEpoch, msg.h.reqId);
    };
    assert(reentrantUbcc.processInvalidationAck(
        reentrantPa, 1, reentrantOutbound.lastInvalidate.h.epoch,
        reentrantOutbound.lastInvalidate.h.reqId));
    assert(reentrantDone);
    assert(reentrantUbcc.findOutstanding(reentrantPa) == nullptr);
    DirEntry reentrantEntry;
    assert(reentrantUbcc.directory().lookup(reentrantPa, reentrantEntry));
    assert(reentrantEntry.epoch == reentrantEpoch + 1);

    // The requester may send UpgradeDone before the final invalidation ack.
    // The cached tuple must commit exactly once before UpgradeAckNotify, and a
    // callback observing the notification must see no live outstanding.
    UBCCController cachedDoneUbcc(
        0, 0, nullptr, 64, 0, 0, 1, 3, &clearWakeCfg);
    HoldBackstoreHost cachedDoneHost;
    CaptureOutbound cachedDoneOutbound;
    cachedDoneUbcc.setHost(&cachedDoneHost);
    cachedDoneUbcc.setOutbound(&cachedDoneOutbound);
    constexpr uint64_t cachedDonePa = 0x10000880;
    constexpr uint64_t cachedDoneEpoch = 81;
    constexpr uint64_t cachedDoneReqId = 3002;
    assert(cachedDoneUbcc.debugSeedResidentForTest(
        cachedDonePa, static_cast<int>(MESIState::G_S),
        (1ULL << 1) | (1ULL << 2), cachedDoneEpoch, false));
    assert(cachedDoneUbcc.processOuterUpgradeReq(
        cachedDonePa, 2, cachedDoneEpoch, cachedDoneReqId, 1,
        UBCC_UpgradeCause::LocalStoreUpgrade));
    assert(cachedDoneUbcc.processOuterUpgradeDone(
        cachedDonePa, 2, cachedDoneEpoch, cachedDoneReqId));
    OutstandingRequest *cachedOutstanding =
        cachedDoneUbcc.findOutstanding(cachedDonePa);
    assert(cachedOutstanding);
    assert(cachedOutstanding->upgradeDoneArrived);
    bool cachedDoneReentered = false;
    cachedDoneOutbound.onUpgradeAck = [&](const CoherenceMessage &msg) {
        cachedDoneReentered = cachedDoneUbcc.processOuterUpgradeDone(
            msg.h.homeLinePa, msg.h.requesterNode,
            cachedDoneEpoch, msg.h.reqId);
    };
    assert(cachedDoneUbcc.processInvalidationAck(
        cachedDonePa, 1, cachedDoneOutbound.lastInvalidate.h.epoch,
        cachedDoneOutbound.lastInvalidate.h.reqId));
    assert(cachedDoneReentered);
    assert(cachedDoneUbcc.findOutstanding(cachedDonePa) == nullptr);
    DirEntry cachedDoneEntry;
    assert(cachedDoneUbcc.directory().lookup(cachedDonePa, cachedDoneEntry));
    assert(cachedDoneEntry.epoch == cachedDoneEpoch + 1);

    // TC98 regression: a home reservation at epoch 69 reserves 70 while the
    // requester carries its own base epoch 10. Pending Batch-RS replay must not
    // cross that live reservation and advance the directory to 71 before Clear.
    UBCCController reservationUbcc(
        0, 0, nullptr, 64, 0, 0, 1, 8, &clearWakeCfg);
    HoldBackstoreHost reservationHost;
    CaptureOutbound reservationOutbound;
    reservationUbcc.setHost(&reservationHost);
    reservationUbcc.setOutbound(&reservationOutbound);
    reservationUbcc.setBatchRsEnabled(true);
    constexpr uint64_t reservationPa = 0x10007800;
    constexpr uint64_t requesterBaseEpoch = 10;
    constexpr uint64_t reservationReqId = 4001;
    assert(reservationUbcc.debugSeedResidentForTest(
        reservationPa, static_cast<int>(MESIState::G_S),
        1ULL << 0, 69, false));
    const auto reservationGrant = reservationUbcc.processOuterRequest(
        reservationPa, UBCC_OuterReqType::GlobalReadShared, false,
        4, 0, requesterBaseEpoch, reservationReqId);
    assert(static_cast<int>(reservationGrant) >= 0);
    OutstandingRequest *reservationOutstanding =
        reservationUbcc.findOutstanding(reservationPa);
    assert(reservationOutstanding);
    assert(reservationOutstanding->reservedEpoch == 70);
    assert(reservationUbcc.debugEnqueuePendingRequesterForTest(
        reservationPa, 5, 0, true, requesterBaseEpoch, 4002));
    assert(reservationUbcc.debugEnqueuePendingRequesterForTest(
        reservationPa, 6, 0, true, requesterBaseEpoch, 4003));
    reservationUbcc.debugReplayPendingRequestersForTest(reservationPa);
    DirEntry reservationEntry;
    assert(reservationUbcc.directory().lookup(reservationPa, reservationEntry));
    assert(reservationEntry.epoch == 69);
    assert(reservationUbcc.findOutstanding(reservationPa) ==
           reservationOutstanding);
    assert(reservationUbcc.processClear(
        reservationPa, 4, requesterBaseEpoch, reservationReqId));
    assert(reservationUbcc.directory().lookup(reservationPa, reservationEntry));
    assert(reservationEntry.epoch == 70);
    OutstandingRequest *secondShared = reservationUbcc.findOutstanding(reservationPa);
    assert(secondShared && secondShared->reqId == 4002);
    assert(reservationUbcc.processClear(reservationPa, 5, 70, 4002));
    assert(reservationUbcc.directory().lookup(reservationPa, reservationEntry));
    assert(reservationEntry.epoch == 71);
    OutstandingRequest *thirdShared = reservationUbcc.findOutstanding(reservationPa);
    assert(thirdShared && thirdShared->reqId == 4003);
    assert(reservationUbcc.processClear(reservationPa, 6, 71, 4003));
    assert(reservationUbcc.directory().lookup(reservationPa, reservationEntry));
    assert(reservationEntry.epoch == 72);
    assert(reservationUbcc.findOutstanding(reservationPa) == nullptr);

    // TC146: a clean metadata snapshot is not evictable while the real data
    // persistence callback still owns its incarnation. Wrong tuple release
    // must not remove the reservation or unpin the entry.
    UBCCController dataPinUbcc(0, 0, nullptr, 64, 0, 0, 1, 8, &clearWakeCfg);
    constexpr uint64_t dataPinPa = 0x10007900;
    assert(dataPinUbcc.debugSeedResidentForTest(
        dataPinPa, static_cast<int>(MESIState::G_M), 1, 17, false));
    assert(!dataPinUbcc.reserveWritebackPersistence(dataPinPa, 0, 16,
                                                   true, 0, 5001, 1));
    assert(!dataPinUbcc.directory().pinned(dataPinPa));
    assert(dataPinUbcc.reserveWritebackPersistence(dataPinPa, 0, 17,
                                                  true, 0, 5001, 1));
    assert(dataPinUbcc.directory().pinned(dataPinPa));
    dataPinUbcc.releaseWritebackPersistence(dataPinPa, 0, 17, true, 0, 5002, 1);
    assert(dataPinUbcc.directory().pinned(dataPinPa));
    dataPinUbcc.releaseWritebackPersistence(dataPinPa, 0, 17, true, 0, 5001, 1);
    assert(!dataPinUbcc.directory().pinned(dataPinPa));

    // Phase1: the fence proof retains a real Batch-RS WAITING_CLEAR past the
    // historical tombstone window, while excluding other-PE and postcut reads.
    {
        UBCCController fenceUbcc(0, 0, nullptr, 64, 0, 0, 1, 3, &commitCfg);
        HoldBackstoreHost fenceHost;
        CaptureOutbound fenceOutbound;
        fenceUbcc.setHost(&fenceHost);
        fenceUbcc.setOutbound(&fenceOutbound);
        fenceUbcc.setBatchRsEnabled(true);
        constexpr uint64_t pa = 0x10001000;
        assert(fenceUbcc.debugSeedResidentForTest(pa, int(MESIState::G_S), 1, 20, false));
        auto wire = [&](uint64_t line, uint64_t id, uint64_t seq, unsigned cpu) {
            CoherenceMessage m;
            m.h.type = CoherenceMessageType::ReadReq;
            m.h.srcNode = m.h.requesterNode = 1;
            m.h.srcSocket = 0; m.h.homeNode = m.h.dstNode = 0;
            m.h.homeLinePa = line; m.h.reqId = id;
            m.h.order.stream = {901, cpu, cpu, 1};
            m.h.order.seq = seq; m.h.order.flags = 1;
            return m;
        };
        const auto read = wire(pa, 6001, 1, 1);
        assert(fenceUbcc.acceptOuterOrder(read));
        assert(fenceUbcc.debugEnqueuePendingRequesterForTest(pa, 1, 0, true, 5, 6001));
        fenceUbcc.debugReplayPendingRequestersForTest(pa);
        auto *live = fenceUbcc.findOutstanding(pa);
        assert(live && live->stage == OpStage::WAITING_CLEAR);
        const uint64_t epoch = live->baseEpoch;
        CoherenceMessage fence;
        fence.h.type = CoherenceMessageType::OuterFenceReq;
        fence.h.srcNode = 1; fence.h.reqId = 7001;
        fence.b.outerFenceReq = UBOuterFenceReqBody{};
        fence.b.outerFenceReq.fence.stream = read.h.order.stream;
        fence.b.outerFenceReq.fence.id = 1;
        fence.b.outerFenceReq.fence.cut = 1;
        fence.b.outerFenceReq.acceptedCount = 1;
        assert(fenceUbcc.processOuterFence(fence));
        const auto grantCount = fenceOutbound.grants.size();
        fenceUbcc.pumpOuterFences();
        assert(fenceOutbound.grants.size() == grantCount);
        assert(fenceUbcc.acceptOuterOrder(wire(pa + 64, 6002, 2, 1)));
        assert(fenceUbcc.acceptOuterOrder(wire(pa + 128, 6003, 1, 2)));
        cc::Tick late = 20000001;
        cc::setUbioTickSource(&late);
        fenceUbcc.wakeup();
        assert(fenceUbcc.findOutstanding(pa) == live);
        assert(!fenceUbcc.processClear(pa, 1, epoch, 6001, 1));
        assert(fenceUbcc.findOutstanding(pa) == live);
        assert(fenceUbcc.processClear(pa, 1, epoch, 6001, 0));
        assert(fenceUbcc.outerOrderSnapshot().ordinary == 2);
        fenceOutbound.rejectedGrantPushes = 1;
        fenceUbcc.pumpOuterFences();
        assert(fenceOutbound.grants.size() == grantCount);
        fenceUbcc.pumpOuterFences();
        assert(fenceOutbound.grants.size() == grantCount + 1);
        assert(fenceOutbound.grants.back().h.type == CoherenceMessageType::OuterFenceResp);
        assert(fenceOutbound.grants.back().b.outerFenceResp.fence.cut == 1);
        assert(fenceUbcc.processOuterFence(fence));
        fenceUbcc.pumpOuterFences();
        assert(fenceOutbound.grants.size() == grantCount + 2);
        late += 20000001;
        fenceUbcc.wakeup();
        assert(fenceUbcc.processClear(pa, 1, epoch, 6001, 0));
        assert(fenceUbcc.processOuterFence(fence));
        fenceUbcc.pumpOuterFences();
        assert(fenceOutbound.grants.size() == grantCount + 3);
        assert(fenceUbcc.findOutstanding(pa) == nullptr);
        cc::setUbioTickSource(nullptr);
    }

    std::fprintf(stderr, "capacity waiter liveness regression passed\n");
    return 0;
}
