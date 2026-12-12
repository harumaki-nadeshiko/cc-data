#include "modules/hamodule/HAController.hh"

#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <vector>

using cc::ha::FlatBitmapDirectory;
using cc::ha::HAController;

namespace {

using AK = HAController::ActionKind;
using EK = HAController::EventKind;
using RK = HAController::RequestKind;

HAController::Payload payload(std::uint64_t value)
{
    return HAController::Payload::fromU64(value);
}

HAController::Payload patternedPayload()
{
    HAController::Payload result;
    result.valid = true;
    for (std::size_t i = 0; i < result.bytes.size(); ++i)
        result.bytes[i] = static_cast<std::uint8_t>((i * 37) ^ 0xa5);
    return result;
}

HAController::Event event(EK kind, std::uint64_t pa, std::uint32_t node,
                          std::uint64_t id = 0,
                          HAController::Payload data = {}, bool present = false,
                          bool dirty = false)
{
    return {kind, pa, node, id, data, present, dirty};
}

HAController makeController(std::uint32_t nodes = 4, std::size_t depth = 4)
{
    return HAController({{0x100000, 64 * 32, 64, nodes}, depth});
}

std::vector<HAController::Action> drain(HAController &ha)
{
    std::vector<HAController::Action> result;
    while (ha.hasAction()) result.push_back(ha.popAction());
    return result;
}

bool has(const std::vector<HAController::Action> &actions, AK kind, std::uint64_t id)
{
    for (const auto &action : actions)
        if (action.kind == kind && action.requestId == id) return true;
    return false;
}

void testBitmapBudgets()
{
    constexpr std::uint64_t budgetBits = FlatBitmapDirectory::MaxPayloadBytes * 8ULL;
    for (std::uint32_t nodes : {2u, 3u, 4u, 6u, 8u, 16u}) {
        const std::uint64_t lines = budgetBits / nodes;
        FlatBitmapDirectory dir({0, lines * 64, 64, nodes});
        assert(dir.payloadBits() == lines * nodes);
        assert(dir.payloadBytes() <= FlatBitmapDirectory::MaxPayloadBytes);
        const std::uint64_t last = (lines - 1) * 64;
        dir.setSharers(last, (std::uint64_t{1} << nodes) - 1);
        assert(dir.sharers(last) == (std::uint64_t{1} << nodes) - 1);
    }
    bool rejected = false;
    try { FlatBitmapDirectory tooLarge({0, (budgetBits / 2 + 1) * 64, 64, 2}); }
    catch (const std::invalid_argument &) { rejected = true; }
    assert(rejected);
    rejected = false;
    try { FlatBitmapDirectory misaligned({1, 64, 64, 2}); }
    catch (const std::invalid_argument &) { rejected = true; }
    assert(rejected);
}

void testSelfRecallCannotBeReplacedByAnEarlyGrant()
{
    auto ha = makeController();
    const uint64_t pa = 0x100000;
    ha.directoryForTest().setSharers(pa, 1);
    assert(ha.submit({pa, 0, RK::Read, 80001}));
    assert(has(drain(ha), AK::FetchOwner, 80001));
    ha.accept(event(EK::InstallAck, pa, 0, 80001));
    assert(drain(ha).empty() && ha.busy(pa));
    ha.accept(event(EK::OwnerData, pa, 0, 80000, payload(99)));
    assert(drain(ha).empty());
    ha.accept(event(EK::OwnerData, pa, 0, 80001, patternedPayload()));
    auto actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory);
    assert(actions[0].data == patternedPayload());
    ha.accept(event(EK::InstallAck, pa, 0, 80001));
    assert(drain(ha).empty() && ha.busy(pa));
    ha.accept(event(EK::PersistenceComplete, pa, 0, 80001));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::GrantRead);
    assert(actions[0].data == patternedPayload());
    ha.accept(event(EK::InstallAck, pa, 0, 80001));
    assert(has(drain(ha), AK::Commit, 80001) && !ha.busy(pa));
}

void testSingletonAndMultiRead()
{
    auto ha = makeController();
    const std::uint64_t pa = 0x100000;

    ha.directoryForTest().setSharers(pa, 1u << 2);
    assert(ha.submit({pa, 2, RK::Read, 9}));
    auto actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::FetchOwner &&
           actions[0].source == 2 && actions[0].target == 2);
    const auto selfLine = payload(0x900d);
    ha.accept(event(EK::OwnerData, pa, 2, 9, selfLine));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory &&
           actions[0].data == selfLine);
    ha.accept(event(EK::PersistenceComplete, pa, 2, 9));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::GrantRead &&
           actions[0].data == selfLine);
    ha.accept({EK::InstallAck, pa, 2, 9});
    drain(ha);

    ha.directoryForTest().setSharers(pa, 1u << 1);
    assert(ha.submit({pa, 2, RK::Read, 10}));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::FetchOwner && actions[0].source == 1);
    const auto fullLine = patternedPayload();
    ha.accept(event(EK::OwnerData, pa, 1, 10, fullLine));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory &&
           actions[0].data == fullLine);
    ha.accept(event(EK::PersistenceComplete, pa, 1, 10));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::GrantRead &&
           actions[0].data == fullLine);
    assert(ha.directory().sharers(pa) == (1u << 1)); // install Ack gates commit
    ha.accept({EK::InstallAck, pa, 2, 10});
    actions = drain(ha);
    assert(has(actions, AK::Commit, 10) && has(actions, AK::Release, 10));
    assert(ha.directory().sharers(pa) == ((1u << 1) | (1u << 2)));

    const std::uint64_t cleanPa = pa + 128;
    ha.directoryForTest().setSharers(cleanPa, 1u << 1);
    assert(ha.submit({cleanPa, 2, RK::Read, 13}));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::FetchOwner);
    ha.accept(event(EK::OwnerNoData, cleanPa, 1, 13));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::FetchMemory);
    ha.accept(event(EK::OwnerData, cleanPa, 2, 13, payload(0xc1ea)));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::GrantRead);

    assert(ha.submit({pa, 3, RK::Read, 11}));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::FetchMemory);
    ha.accept(event(EK::OwnerData, pa, 3, 11, payload(0xdef)));
    assert(has(drain(ha), AK::GrantRead, 11));
    ha.accept({EK::InstallAck, pa, 3, 11});
    drain(ha);
    assert(ha.directory().sharers(pa) == 0xe);

    const std::uint64_t multiPa = pa + 64;
    ha.directoryForTest().setSharers(multiPa, (1u << 1) | (1u << 2));
    assert(ha.submit({multiPa, 2, RK::Read, 12}));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::FetchMemory);
    const auto memoryLine = payload(0x12345678);
    ha.accept(event(EK::OwnerData, multiPa, 2, 12, memoryLine));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::GrantRead &&
           actions[0].data == memoryLine);
}

void testWriterBarrierAndAckQueueGating()
{
    auto ha = makeController(4, 2);
    const std::uint64_t pa = 0x100040;
    ha.directoryForTest().setSharers(pa, (1u << 0) | (1u << 1) | (1u << 2));
    const auto writeLine = payload(0x20);
    assert(ha.submit({pa, 3, RK::Write, 20, writeLine}));
    assert(ha.submit({pa, 0, RK::Read, 21}));
    assert(ha.queued(pa) == 1);
    auto actions = drain(ha);
    assert(actions.size() == 3); // invalidates gate the write-back grant
    ha.accept({EK::InvalidateAck, pa, 2, 20});
    ha.accept({EK::InvalidateAck, pa, 0, 999}); // stale ID ignored
    ha.accept({EK::InvalidateAck, pa, 0, 20});
    assert(drain(ha).empty());
    ha.accept({EK::InvalidateAck, pa, 1, 20});
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory &&
           actions[0].data == writeLine);
    assert(ha.directory().sharers(pa) == 0x7 && ha.queued(pa) == 1);
    ha.accept({EK::InstallAck, pa, 3, 20}); // cannot install before persistence
    ha.accept({EK::PersistenceComplete, pa, 3, 999}); // stale ID ignored
    assert(drain(ha).empty() && ha.queued(pa) == 1);
    ha.accept({EK::PersistenceComplete, pa, 3, 20});
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::GrantWrite &&
           actions[0].data == writeLine);
    assert(ha.directory().sharers(pa) == 0x7);
    ha.accept({EK::InstallAck, pa, 3, 999});
    assert(drain(ha).empty() && ha.queued(pa) == 1);
    ha.accept({EK::InstallAck, pa, 3, 20});
    actions = drain(ha);
    assert(has(actions, AK::Commit, 20) && has(actions, AK::Release, 20));
    assert(has(actions, AK::FetchOwner, 21)); // queued request starts only now
    assert(ha.directory().sharers(pa) == 0x8);
    ha.accept({EK::InstallAck, pa, 3, 20}); // duplicate cannot finish request 21
    assert(drain(ha).empty() && ha.busy(pa));

    const std::uint64_t handoffPa = pa + 64;
    ha.directoryForTest().setSharers(handoffPa, 1u << 1);
    const auto handoffLine = payload(0x22);
    assert(ha.submit({handoffPa, 2, RK::Write, 22, handoffLine}));
    actions = drain(ha);
    assert(actions.size() == 2 && has(actions, AK::FetchOwner, 22) &&
           has(actions, AK::Invalidate, 22));
    assert(actions[0].source == 1 && actions[1].target == 1);
    ha.accept(event(EK::InvalidateAck, handoffPa, 1, 22));
    assert(drain(ha).empty()); // owner recall also gates persistence
    ha.accept(event(EK::OwnerData, handoffPa, 1, 22, payload(0xdead)));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory &&
           actions[0].data == handoffLine); // old owner data cannot replace write
    ha.accept(event(EK::PersistenceComplete, handoffPa, 2, 22));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::GrantWrite &&
           actions[0].data == handoffLine);
    assert(ha.directory().sharers(handoffPa) == (1u << 1) && ha.busy(handoffPa));
    ha.accept(event(EK::InstallAck, handoffPa, 2, 22));
    actions = drain(ha);
    assert(has(actions, AK::Commit, 22) && has(actions, AK::Release, 22));
    assert(ha.directory().sharers(handoffPa) == (1u << 2) && !ha.busy(handoffPa));
}

void testDifferentAddressConcurrencyAndBroadcast()
{
    auto ha = makeController();
    const std::uint64_t a = 0x100080, b = 0x1000c0;
    assert(ha.submit({a, 0, RK::Read, 30}));
    assert(ha.submit({b, 1, RK::Read, 31}));
    auto actions = drain(ha);
    assert(has(actions, AK::FetchMemory, 30) && has(actions, AK::FetchMemory, 31));

    ha.accept(event(EK::OwnerData, b, 1, 31, payload(31)));
    assert(has(drain(ha), AK::GrantRead, 31));
    ha.accept({EK::InstallAck, b, 1, 31});
    drain(ha);
    assert(!ha.busy(b) && ha.busy(a));

    const std::uint64_t c = 0x100100;
    assert(ha.beginBroadcastReconstruction(c, 40));
    actions = drain(ha);
    assert(actions.size() == 4);
    ha.accept(event(EK::ProbeResponse, c, 2, 40, {}, true));
    ha.accept(event(EK::ProbeResponse, c, 2, 40, {}, false)); // duplicate ignored
    ha.accept(event(EK::ProbeResponse, c, 0, 39, {}, true));  // stale ignored
    ha.accept(event(EK::ProbeResponse, c, 3, 40, {}, true));
    ha.accept(event(EK::ProbeResponse, c, 0, 40, {}, false));
    ha.accept(event(EK::ProbeResponse, c, 1, 40, {}, false));
    actions = drain(ha);
    assert(has(actions, AK::Commit, 40) && has(actions, AK::Release, 40));
    assert(ha.directory().sharers(c) == ((1u << 2) | (1u << 3)));
}

void testWritebackEvictAndPeerExit()
{
    auto ha = makeController();
    const std::uint64_t publicationPa = 0x100740;
    ha.directoryForTest().setSharers(publicationPa, 3);
    auto publication = event(EK::Writeback, publicationPa, 0, 489,
                             patternedPayload(), false, true);
    publication.memoryOnly = true;
    ha.accept(publication);
    assert(has(drain(ha), AK::PersistMemory, 489));
    ha.accept(event(EK::PersistenceComplete, publicationPa, 0, 489));
    assert(ha.directory().sharers(publicationPa) == 3);
    // Publication/release is not an assignment of the complete directory.
    const std::uint64_t sharedPa = 0x100700;
    ha.directoryForTest().setSharers(sharedPa, (1u << 1) | (1u << 2));
    ha.accept(event(EK::Writeback, sharedPa, 1, 490,
                    patternedPayload(), false, true));
    assert(has(drain(ha), AK::PersistMemory, 490));
    ha.accept(event(EK::PersistenceComplete, sharedPa, 1, 490));
    assert(ha.directory().sharers(sharedPa) == (1u << 2));
    ha.accept(event(EK::PersistenceComplete, sharedPa, 1, 490));
    assert(ha.directory().sharers(sharedPa) == (1u << 2));
    ha.accept(event(EK::Writeback, sharedPa, 1, 491,
                    patternedPayload(), true, true));
    assert(has(drain(ha), AK::PersistMemory, 491));
    ha.accept(event(EK::PersistenceComplete, sharedPa, 1, 491));
    assert(ha.directory().sharers(sharedPa) == ((1u << 1) | (1u << 2)));
    const std::uint64_t pa = 0x100140;
    const auto fullLine = patternedPayload();
    ha.accept(event(EK::Writeback, pa, 2, 50, fullLine, true, true));
    auto actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory &&
           actions[0].data == fullLine);
    assert(ha.directory().sharers(pa) == 0); // persistence gates stable state
    ha.accept(event(EK::PersistenceComplete, pa, 2, 50));
    assert(ha.directory().sharers(pa) == (1u << 2));
    ha.accept({EK::Evict, pa, 2});
    assert(ha.directory().sharers(pa) == 0);
    ha.directoryForTest().setSharers(pa, (1u << 1) | (1u << 3));
    ha.accept({EK::PeerExit, pa, 1});
    assert(ha.directory().sharers(pa) == (1u << 3));

    ha.directoryForTest().setSharers(pa, 1u << 3);
    ha.accept({EK::PeerExit, pa, 3});
    assert(ha.directory().sharers(pa) == (1u << 3)); // never claim stale memory
    assert(!ha.submit({pa, 0, RK::Read, 51}));
    assert(has(drain(ha), AK::Reject, 51));

    const std::uint64_t wbPa = 0x100180;
    ha.directoryForTest().setSharers(wbPa, 1u << 1);
    ha.accept(event(EK::Writeback, wbPa, 1, 52, fullLine, true, true));
    drain(ha);
    ha.accept({EK::Evict, wbPa, 1});
    assert(ha.directory().sharers(wbPa) == (1u << 1));
    ha.accept(event(EK::PersistenceComplete, wbPa, 1, 52));
    assert(ha.directory().sharers(wbPa) == 0); // clear only after persistence

    HAController::Payload invalid;
    ha.accept(event(EK::Writeback, wbPa, 1, 53, invalid, true, true));
    assert(drain(ha).empty());

    const std::uint64_t failedPa = 0x1001c0;
    ha.directoryForTest().setSharers(failedPa, 1u << 2);
    ha.accept(event(EK::Writeback, failedPa, 2, 54, fullLine, false, true));
    assert(has(drain(ha), AK::PersistMemory, 54));
    ha.accept(event(EK::WritebackFailed, failedPa, 2, 54));
    assert(ha.directory().sharers(failedPa) == (1u << 2));
    ha.accept(event(EK::Writeback, failedPa, 2, 55, fullLine, false, true));
    assert(has(drain(ha), AK::PersistMemory, 55));
}

void testOverflowTransactionsAreTransient()
{
    auto ha = makeController();
    const std::uint64_t pa = 0x200000; // exact-directory miss
    assert(ha.submit({pa, 2, RK::Read, 60}));
    auto actions = drain(ha);
    assert(actions.size() == 4);
    for (std::uint32_t node = 0; node < 4; ++node)
        ha.accept(event(EK::ProbeResponse, pa, node, 60, {}, node == 1));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::FetchOwner);
    ha.accept(event(EK::OwnerData, pa, 1, 60, payload(0x1234)));
    assert(has(drain(ha), AK::PersistMemory, 60));
    ha.accept(event(EK::PersistenceComplete, pa, 1, 60));
    assert(has(drain(ha), AK::GrantRead, 60));
    ha.accept(event(EK::InstallAck, pa, 2, 60));
    actions = drain(ha);
    assert(has(actions, AK::Commit, 60) && has(actions, AK::Release, 60));
    assert(!ha.busy(pa));

    assert(ha.submitOverflow({pa + 64, 3, RK::Write, 61,
                              payload(0x5678)}));
    drain(ha);
    for (std::uint32_t node = 0; node < 4; ++node)
        ha.accept(event(EK::ProbeResponse, pa + 64, node, 61, {}, node < 2));
    actions = drain(ha);
    assert(has(actions, AK::Invalidate, 61));
    ha.accept(event(EK::InvalidateAck, pa + 64, 0, 61));
    ha.accept(event(EK::InvalidateAck, pa + 64, 1, 61));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory &&
           actions[0].data == payload(0x5678));
    ha.accept(event(EK::PersistenceComplete, pa + 64, 3, 61));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::GrantWrite &&
           actions[0].data == payload(0x5678));
    assert(ha.busy(pa + 64));
    ha.accept(event(EK::InstallAck, pa + 64, 3, 61));
    assert(!ha.busy(pa + 64));
}

void testUnavailableRejectKeepsControllerLive()
{
    auto ha = makeController();
    const std::uint64_t pa = 0x1001c0;
    assert(ha.submit({pa, 1, RK::Read, 70}));
    assert(has(drain(ha), AK::FetchMemory, 70));
    ha.accept(event(EK::Unavailable, pa, 1, 70));
    auto actions = drain(ha);
    assert(has(actions, AK::Reject, 70));
    assert(!ha.busy(pa));
    assert(!ha.submit({pa, 2, RK::Read, 71}));
    assert(has(drain(ha), AK::Reject, 71));
}

void testMaskedWrites()
{
    auto ha = makeController();
    const std::uint64_t pa = 0x100200;
    HAController::Payload patch;
    patch.valid = true;
    patch.bytes[1] = 0xaa;
    patch.bytes[63] = 0xbb;
    const std::uint64_t mask = (std::uint64_t{1} << 1) |
                               (std::uint64_t{1} << 63);

    auto base = patternedPayload();
    auto merged = base;
    merged.bytes[1] = patch.bytes[1];
    merged.bytes[63] = patch.bytes[63];
    ha.directoryForTest().setSharers(pa, 1u << 2);
    // A singleton requester uploads its merged local line; Home persists it
    // before issuing a permission-only UseLocal grant, without a self recall.
    assert(ha.submit({pa, 2, RK::Write, 80, merged, mask, true}));
    auto actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory);
    auto finalLine = actions[0].data;
    assert(finalLine.bytes[1] == 0xaa && finalLine.bytes[63] == 0xbb);
    assert(finalLine.bytes[0] == base.bytes[0] && finalLine.bytes[62] == base.bytes[62]);
    for (std::size_t i = 0; i < base.bytes.size(); ++i) {
        const auto expected = (mask & (std::uint64_t{1} << i)) ?
            patch.bytes[i] : base.bytes[i];
        assert(finalLine.bytes[i] == expected);
    }
    assert(ha.directory().sharers(pa) == (1u << 2));
    ha.accept(event(EK::PersistenceComplete, pa, 2, 80));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::GrantWrite &&
           actions[0].grantMode == HAController::GrantMode::UseLocal &&
           !actions[0].data.valid);
    assert(ha.busy(pa));
    ha.accept({EK::InstallAck, pa, 2, 80});
    drain(ha);
    assert(ha.directory().sharers(pa) == (1u << 2));

    // Without the full-line certificate a singleton must never persist the
    // zero-filled bytes outside the architectural mask or self-recall a blocked
    // requester. Reject it without changing memory/directory state.
    assert(ha.submit({pa, 2, RK::Write, 86, patch, mask}));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::Reject &&
           actions[0].permanentReject && !ha.busy(pa));
    assert(ha.directory().sharers(pa) == (1u << 2));

    const std::uint64_t memoryPa = pa + 64;
    ha.directoryForTest().setSharers(memoryPa, (1u << 0) | (1u << 1));
    assert(ha.submit({memoryPa, 3, RK::Write, 81, patch, mask}));
    actions = drain(ha);
    assert(has(actions, AK::FetchMemory, 81));
    assert(has(actions, AK::Invalidate, 81));
    // Full-line memory data alone cannot grant while old participants retain
    // copies. Both actual invalidation acknowledgements are required, and
    // the eventual partial writer must preserve all other 62 bytes.
    ha.accept(event(EK::OwnerData, memoryPa, 3, 81, base));
    assert(drain(ha).empty());
    ha.accept(event(EK::InvalidateAck, memoryPa, 0, 81));
    assert(drain(ha).empty());
    ha.accept(event(EK::InvalidateAck, memoryPa, 1, 81));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory);
    for (std::size_t i = 0; i < base.bytes.size(); ++i) {
        assert(actions[0].data.bytes[i] ==
               ((mask & (std::uint64_t{1} << i)) ? patch.bytes[i] : base.bytes[i]));
    }
    ha.accept(event(EK::PersistenceComplete, memoryPa, 3, 81));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::GrantWrite &&
           actions[0].data == merged);
    ha.accept(event(EK::InstallAck, memoryPa, 3, 81));
    drain(ha);

    const std::uint64_t remotePa = pa + 192;
    ha.directoryForTest().setSharers(remotePa, 1u << 1);
    assert(ha.submit({remotePa, 3, RK::Write, 84, patch, mask}));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::FetchOwner &&
           actions[0].source == 1);
    ha.accept(event(EK::OwnerData, remotePa, 1, 84, base));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory &&
           actions[0].data == merged);
    ha.accept(event(EK::PersistenceComplete, remotePa, 3, 84));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::GrantWrite &&
           actions[0].data == merged);
    ha.accept(event(EK::InstallAck, remotePa, 3, 84));
    drain(ha);
    assert(!ha.busy(remotePa));

    const std::uint64_t cleanPa = pa + 256;
    ha.directoryForTest().setSharers(cleanPa, 1u << 1);
    assert(ha.submit({cleanPa, 3, RK::Write, 85, patch, mask}));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::FetchOwner);
    ha.accept(event(EK::OwnerNoData, cleanPa, 1, 85));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::FetchMemory);
    ha.accept(event(EK::RetryableBusy, cleanPa, 3, 85));
    assert(ha.busy(cleanPa) && drain(ha).empty());
    assert(ha.retryTransient(cleanPa, 85));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::FetchMemory);
    ha.accept(event(EK::OwnerData, cleanPa, 3, 85, base));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory &&
           actions[0].data == merged);
    ha.accept(event(EK::PersistenceComplete, cleanPa, 3, 85));
    actions = drain(ha);
    assert(actions.size() == 1 && actions[0].kind == AK::GrantWrite &&
           actions[0].data == merged);
    ha.accept(event(EK::InstallAck, cleanPa, 3, 85));
    drain(ha);
    assert(!ha.busy(cleanPa));

    const std::uint64_t busyPa = pa + 128;
    assert(ha.submit({busyPa, 0, RK::Read, 82}));
    drain(ha);
    ha.accept(event(EK::RetryableBusy, busyPa, 0, 82));
    assert(has(drain(ha), AK::Reject, 82));
    assert(!ha.busy(busyPa));
    assert(ha.submit({busyPa, 0, RK::Read, 83})); // line was not poisoned
    assert(has(drain(ha), AK::FetchMemory, 83));
}

void testPartialWriteAtomicFallback()
{
    using namespace cc::glob;
    // Exercise exact and overflow, every 4/8-byte field, and every byte of the
    // persisted line. A no-data atomic recall must read the merged backing,
    // including the 56 bytes not covered by the preceding ordinary store.
    for (bool overflow : {false, true}) {
        for (unsigned size : {4u, 8u}) {
            for (unsigned offset = 0; offset < 64; offset += size) {
                auto ha = makeController(2);
                const uint64_t pa = overflow ? 0x200000 : 0x100000;
                auto uploaded = patternedPayload();
                for (unsigned i = 0; i < 8; ++i) uploaded.bytes[i] = 0x3c;
                if (!overflow) ha.directoryForTest().setSharers(pa, 1);
                assert(ha.submit({pa, 0, RK::Write, 100, uploaded, 0xff, true}));
                if (overflow) {
                    auto probes = drain(ha);
                    assert(probes.size() == 2 && probes[0].kind == AK::Probe);
                    ha.accept(event(EK::ProbeResponse, pa, 0, 100, {}, true));
                    ha.accept(event(EK::ProbeResponse, pa, 1, 100));
                }
                auto actions = drain(ha);
                assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory &&
                       actions[0].data == uploaded);
                const auto backing = actions[0].data;
                ha.accept(event(EK::PersistenceComplete, pa, 0, 100));
                actions = drain(ha);
                assert(actions.size() == 1 && actions[0].kind == AK::GrantWrite &&
                       actions[0].grantMode == HAController::GrantMode::UseLocal);
                ha.accept(event(EK::InstallAck, pa, 0, 100));
                drain(ha);

                HAController::Request request(pa, 0, RK::Atomic, 101);
                auto &wire = request.atomicWire;
                wire.h.type = CoherenceMessageType::AtomicReq;
                wire.h.homeLinePa = pa;
                wire.h.reqId = 1;
                wire.b.atomicReq = UBAtomicReqBody{};
                wire.b.atomicReq.sessionId = 101;
                wire.b.atomicReq.op = AtomicOp::Exchange;
                wire.b.atomicReq.size = size;
                wire.b.atomicReq.offset = offset;
                wire.b.atomicReq.operand = 0x11223344;
                assert(ha.submit(request));
                if (overflow) {
                    auto probes = drain(ha);
                    assert(probes.size() == 2 && probes[0].kind == AK::Probe);
                    ha.accept(event(EK::ProbeResponse, pa, 0, 101, {}, true));
                    ha.accept(event(EK::ProbeResponse, pa, 1, 101));
                }
                actions = drain(ha);
                assert(actions.size() == 1 && actions[0].kind == AK::FetchOwner);
                ha.accept(event(EK::OwnerNoData, pa, 0, 101));
                actions = drain(ha);
                assert(actions.size() == 1 && actions[0].kind == AK::FetchMemory);
                ha.accept(event(EK::OwnerData, pa, 0, 101, backing));
                actions = drain(ha);
                assert(actions.size() == 1 && actions[0].kind == AK::PersistMemory);
                auto expected = backing;
                encodeLE(expected.bytes.data() + offset, size, wire.b.atomicReq.operand);
                assert(actions[0].data == expected);
                ha.accept(event(EK::PersistenceComplete, pa, 0, 101));
                actions = drain(ha);
                assert(has(actions, AK::AtomicResult, 101));
                for (const auto &action : actions)
                    if (action.kind == AK::AtomicResult)
                        assert(action.atomicResult.oldValue ==
                               decodeLE(backing.bytes.data() + offset, size));
                assert(!ha.busy(pa));
            }
        }
    }
}

cc::glob::CoherenceMessage orderedWire(cc::glob::CoherenceMessageType type,
    uint64_t line, uint64_t id, uint64_t seq, uint8_t flags,
    cc::order::Stream stream = {700, 2, 3, 1})
{
    cc::glob::CoherenceMessage m;
    m.h.type = type; m.h.srcNode = 0; m.h.srcSocket = 0;
    m.h.homeNode = m.h.dstNode = 0;
    m.h.homeLinePa = line; m.h.reqId = id;
    m.h.order.stream = stream; m.h.order.seq = seq;
    m.h.order.flags = flags; m.h.order.domain = cc::order::Domain::Outer;
    return m;
}

cc::glob::CoherenceMessage cutFence(cc::order::Stream stream, uint64_t id,
                                  uint64_t cut, uint64_t count)
{
    auto m = orderedWire(cc::glob::CoherenceMessageType::OuterFenceReq,
                         0, 0xf000 + id, 0, 0, stream);
    m.b.outerFenceReq = cc::glob::UBOuterFenceReqBody{};
    m.b.outerFenceReq.fence.stream = stream;
    m.b.outerFenceReq.fence.id = id; m.b.outerFenceReq.fence.cut = cut;
    m.b.outerFenceReq.acceptedCount = count;
    return m;
}

void testOuterFenceRealCompletionAndNoncollectiveCut()
{
    using namespace cc::glob;
    auto ha = makeController();
    const uint64_t a = 0x100000, b = a + 64, c = a + 128;
    HAController::Request store(a, 0, RK::Write, 800, payload(9));
    store.orderWire = orderedWire(CoherenceMessageType::HAPermissionReq, a, 800, 1, 2);
    store.orderWire.b.haPermissionReq.operation = HAOperation::Write;
    store.orderWire.b.haPermissionReq.permissionEpoch = 17;
    ha.directoryForTest().setSharers(a, (1u << 1) | (1u << 2));
    assert(ha.submit(store));
    drain(ha);

    // Same stream on another source socket is part of the same PE cut.
    HAController::Request load(b, 0, RK::Read, 801);
    load.orderWire = orderedWire(CoherenceMessageType::HAPermissionReq, b, 801, 2, 1);
    load.orderWire.h.srcSocket = 1;
    assert(ha.submit(load)); drain(ha);
    auto fence = cutFence(store.orderWire.h.order.stream, 1, 2, 2);
    assert(ha.processOuterFence(fence));
    unsigned sent = 0;
    auto pump = [&] { ha.pumpOuterFences(0, 0, [&](const CoherenceMessage &) { ++sent; return true; }); };
    pump(); assert(sent == 0);
    ha.accept(event(EK::InvalidateAck, a, 1, 800)); drain(ha);
    pump(); assert(sent == 0);
    ha.accept(event(EK::InvalidateAck, a, 2, 800));
    assert(has(drain(ha), AK::PersistMemory, 800));
    pump(); assert(sent == 0);
    ha.accept(event(EK::PersistenceComplete, a, 0, 800));
    assert(has(drain(ha), AK::GrantWrite, 800));
    ha.accept(event(EK::OwnerData, b, 0, 801, payload(4)));
    assert(has(drain(ha), AK::GrantRead, 801));
    pump(); assert(sent == 0); // grants are not InstallAck
    ha.accept(event(EK::InstallAck, a, 0, 800)); drain(ha);
    ha.accept(event(EK::InstallAck, b, 0, 999)); drain(ha);
    pump(); assert(sent == 0); // wrong identity cannot close the load hole

    HAController::Request post(c, 0, RK::Read, 802);
    post.orderWire = orderedWire(CoherenceMessageType::HAPermissionReq, c, 802, 3, 1);
    assert(ha.submit(post)); drain(ha);
    HAController::Request other(c + 64, 1, RK::Read, 803);
    other.orderWire = orderedWire(CoherenceMessageType::HAPermissionReq, c + 64,
                                  803, 1, 1, {700, 7, 8, 1});
    other.orderWire.h.srcNode = 1;
    assert(ha.submit(other)); drain(ha);
    ha.setAtomicTick(20000001); // beyond the old short replay window
    ha.accept(event(EK::InstallAck, b, 0, 801)); drain(ha);
    ha.pumpOuterFences(0, 0, [&](const CoherenceMessage &) { ++sent; return false; });
    assert(sent == 1 && ha.busy(c) && ha.busy(c + 64));
    pump(); assert(sent == 2); // rejected send retains exact terminal
    pump(); assert(sent == 2);
    assert(ha.processOuterFence(fence)); pump(); assert(sent == 3);
    auto changed = fence; ++changed.b.outerFenceReq.fence.cut;
    assert(!ha.processOuterFence(changed));
    assert(ha.outerOrderSnapshot().ordinary == 2); // unrelated/postcut remain live

    auto retire = cutFence(fence.b.outerFenceReq.fence.stream, 0, 2, 0);
    retire.b.outerFenceReq.terminalEvidence = 1;
    retire.b.outerFenceReq.retireThrough = 1;
    assert(ha.processOuterFence(retire)); pump();
    assert(ha.outerOrderSnapshot().retained == 2);
    assert(ha.outerOrderSnapshot().terminal == 0);
    assert(ha.processOuterFence(retire)); pump(); // duplicate housekeeping reconstructs
    assert(ha.outerOrderSnapshot().terminal == 0);
}

void testOuterFenceArrivalPublicationAndFilters()
{
    using namespace cc::glob;
    {
        auto ha = makeController();
        auto publication = event(EK::Writeback, 0x100000, 0, 700, payload(11));
        publication.memoryOnly = true;
        publication.orderWire = orderedWire(CoherenceMessageType::WritebackReq,
                                            0x100000, 700, 1, 2);
        publication.orderWire.b.writebackReq.kind = UBWritebackKind::InternalPublication;
        ha.accept(publication);
        assert(has(drain(ha), AK::PersistMemory, 700));
        auto fence = cutFence(publication.orderWire.h.order.stream, 1, 1, 1);
        assert(ha.processOuterFence(fence));
        unsigned sent = 0;
        auto pump = [&] { ha.pumpOuterFences(0, 0, [&](const CoherenceMessage &) { ++sent; return true; }); };
        pump(); assert(sent == 0 && ha.outerOrderSnapshot().publication == 1);
        ha.accept(event(EK::PersistenceComplete, 0x100000, 0, 701));
        pump(); assert(sent == 0);
        ha.setAtomicTick(20000001);
        ha.accept(event(EK::PersistenceComplete, 0x100000, 0, 700));
        pump(); assert(sent == 1 && ha.outerOrderSnapshot().publication == 0);
    }
    cc::order::HomeOrder home;
    auto write = orderedWire(CoherenceMessageType::WritebackReq, 0x100000, 1, 1, 2);
    write.b.writebackReq.kind = UBWritebackKind::InternalPublication;
    write.b.writebackReq.byteMask = ~uint64_t{0};
    assert(home.accept(write, 1));
    auto fence = cutFence(write.h.order.stream, 1, 2, 2);
    assert(home.processFence(fence, 2));
    unsigned sent = 0;
    auto pump = [&] { home.pump(0, 0, [&](const CoherenceMessage &) { ++sent; return true; }); };
    home.complete(write); pump(); assert(sent == 0); // empty live set != arrival proof
    auto read = orderedWire(CoherenceMessageType::ReadReq, 0x100040, 2, 2, 1);
    assert(home.accept(read, 4));
    pump(); assert(sent == 0);
    home.complete(read); pump(); assert(sent == 1);

    // Store-only filter does not wait for a live preceding load.
    auto pendingLoad = orderedWire(CoherenceMessageType::ReadReq, 0x100080, 3, 3, 1);
    assert(home.accept(pendingLoad, 5));
    auto stores = cutFence(write.h.order.stream, 2, 3, 1);
    stores.b.outerFenceReq.fence.access = cc::order::AccessClass::Stores;
    assert(home.processFence(stores, 6)); pump(); assert(sent == 2);

    // The housekeeping path frees terminal identities without architecture fences.
    cc::order::HomeOrder relaxed;
    for (uint64_t seq = 1; seq != 8193; ++seq) {
        auto m = orderedWire(CoherenceMessageType::ReadReq, 0x100000, seq, seq, 1);
        assert(relaxed.accept(m, seq)); relaxed.complete(m);
        if (seq % 32 == 0) {
            auto retire = cutFence(m.h.order.stream, 0, seq, 0);
            retire.h.reqId = seq;
            retire.b.outerFenceReq.terminalEvidence = 1;
            assert(relaxed.processFence(retire, seq));
            relaxed.pump(0, 0, [](const CoherenceMessage &) { return true; });
            assert(relaxed.snapshot(seq).retained == 0);
            assert(!relaxed.accept(m, seq)); // retired duplicate cannot resurrect
        }
    }
    // Repeated real context generations must not consume one stream slot per
    // round. Terminal housekeeping permits compact late-generation rejection.
    cc::order::HomeOrder generations;
    for (uint64_t generation = 1; generation != 1025; ++generation) {
        auto m = orderedWire(CoherenceMessageType::ReadReq, 0x100000, 1, 1, 1,
                             {700, 2, 3, generation});
        assert(generations.accept(m, generation)); generations.complete(m);
        auto retire = cutFence(m.h.order.stream, 0, 1, 0);
        retire.h.reqId = generation;
        retire.b.outerFenceReq.terminalEvidence = 1;
        assert(generations.processFence(retire, generation));
        generations.pump(0, 0, [](const CoherenceMessage &) { return true; });
        assert(generations.snapshot(generation).retained == 0);
        if (generation > 1) {
            m.h.order.stream.generation = generation - 1;
            assert(!generations.accept(m, generation));
            retire.b.outerFenceReq.fence.stream.generation = generation - 1;
            assert(generations.processFence(retire, generation));
            unsigned receipt = 0;
            generations.pump(0, 0, [&](const CoherenceMessage &) { ++receipt; return true; });
            assert(receipt == 1);
        }
    }
    cc::order::HomeOrder bounded;
    for (uint64_t seq = 1; seq <= cc::order::HomeOrder::MaxResponsibilities - 512; ++seq) {
        auto m = orderedWire(CoherenceMessageType::ReadReq, 0x100000, seq, seq, 1);
        assert(bounded.accept(m, seq));
    }
    auto full = orderedWire(CoherenceMessageType::ReadReq, 0x100040, 4000, 4000, 1);
    assert(!bounded.accept(full, 4000));
    auto recovery = orderedWire(CoherenceMessageType::WritebackReq, 0x100000, 5000, 1, 2);
    recovery.b.writebackReq.kind = UBWritebackKind::InternalPublication;
    assert(bounded.accept(recovery, 4001)); // recovery credit survives demand saturation
    auto liveCut = cutFence(full.h.order.stream, 0, 4000, 0);
    liveCut.b.outerFenceReq.terminalEvidence = 1;
    assert(bounded.processFence(liveCut, 4002));
    unsigned early = 0;
    bounded.pump(0, 0, [&](const CoherenceMessage &) { ++early; return true; });
    assert(early == 0); // requester evidence never overrides matching live work
}

void testOuterFenceDomainAndAtomicAck()
{
    using namespace cc::glob;
    const char *old = std::getenv("EP_ORDER_DOMAIN");
    const std::string saved = old ? old : "";
    for (bool wide : {false, true}) {
        setenv("EP_ORDER_DOMAIN", wide ? "wide-ISH" : "split-ISH", 1);
        cc::order::HomeOrder home;
        auto m = orderedWire(CoherenceMessageType::ReadReq, 0x100000, 1, 1, 1);
        assert(home.accept(m, 1));
        auto f = cutFence(m.h.order.stream, 1, 1, 0);
        f.b.outerFenceReq.terminalEvidence = 1;
        f.b.outerFenceReq.fence.domain = cc::order::Domain::Inner;
        assert(home.processFence(f, 2));
        unsigned sent = 0;
        home.pump(1, 0, [&](const CoherenceMessage &) { ++sent; return true; });
        assert(sent == unsigned(!wide)); // split ISH excludes the other node
        home.complete(m);
        home.pump(1, 0, [&](const CoherenceMessage &) { ++sent; return true; });
        assert(sent == 1);
    }
    if (old) setenv("EP_ORDER_DOMAIN", saved.c_str(), 1); else unsetenv("EP_ORDER_DOMAIN");

    auto ha = makeController();
    HAController::Request atomic(0x100000, 0, RK::Atomic, 900);
    atomic.atomicWire = orderedWire(CoherenceMessageType::AtomicReq, 0x100000, 1, 1, 3);
    atomic.atomicWire.b.atomicReq = UBAtomicReqBody{};
    atomic.atomicWire.b.atomicReq.sessionId = 700;
    atomic.atomicWire.b.atomicReq.op = AtomicOp::FetchAdd;
    atomic.atomicWire.b.atomicReq.operand = 1;
    assert(ha.submit(atomic)); drain(ha);
    ha.accept(event(EK::OwnerData, 0x100000, 0, 900, payload(2))); drain(ha);
    ha.accept(event(EK::PersistenceComplete, 0x100000, 0, 900)); drain(ha);
    auto fence = cutFence(atomic.atomicWire.h.order.stream, 1, 1, 1);
    assert(ha.processOuterFence(fence));
    unsigned sent = 0;
    auto pump = [&] { ha.pumpOuterFences(0, 0, [&](const CoherenceMessage &) { ++sent; return true; }); };
    pump(); assert(sent == 0 && ha.outerOrderSnapshot().atomicAck == 1);
    CoherenceMessage ack;
    ack.h.type = CoherenceMessageType::AtomicAck; ack.h.srcNode = 1;
    ack.b.atomicAck.sessionId = 700; ack.b.atomicAck.retireThrough = 1;
    assert(!ha.processAtomicAck(ack)); pump(); assert(sent == 0);
    ack.h.srcNode = 0; assert(ha.processAtomicAck(ack));
    pump(); assert(sent == 1 && ha.outerOrderSnapshot().atomicAck == 0);
    assert(ha.processAtomicAck(ack)); pump(); assert(sent == 1);
}

} // namespace

int main()
{
    {
        using namespace cc::glob;
        auto ha=makeController(8,32);
        const uint64_t line=0x100000;
        std::vector<HAController::Request> ll;
        for(unsigned n=0;n<8;++n) {
            HAController::Request r(line,n,RK::Atomic,10000+n);
            auto &m=r.atomicWire; m.h.homeLinePa=line; m.h.srcNode=n; m.h.reqId=1;
            m.b.atomicReq=UBAtomicReqBody{}; m.b.atomicReq.sessionId=999;
            m.b.atomicReq.op=AtomicOp::ReserveRead; m.b.atomicReq.monitor={n,n,1};
            ll.push_back(r); assert(ha.submit(r));
        }
        for(unsigned n=0;n<8;++n) {
            auto a=drain(ha);
            assert(a.size()==1 && a[0].kind==AK::FetchMemory && a[0].requestId==10000+n);
            ha.accept(event(EK::OwnerData,line,n,10000+n,payload(n)));
            a=drain(ha); assert(a.size()==1 && a[0].kind==AK::PersistMemory);
            ha.accept(event(EK::PersistenceComplete,line,n,10000+n));
            a=drain(ha);
            UBAtomicRespBody token;
            for(const auto &action:a) {
                assert(action.kind!=AK::RevokeReservation);
                if(action.kind==AK::AtomicResult) token=action.atomicResult;
            }
            assert(token.reservationId && !ha.busy(line));
            assert(ha.submit(ll[n])); a=drain(ha);
            assert(a.size()==1 && a[0].kind==AK::AtomicResult && a[0].atomicResult.reservationId==token.reservationId);
            auto sc=ll[n]; sc.requestId=20000+n; sc.atomicWire.h.reqId=2;
            auto &d=sc.atomicWire.b.atomicReq; d.op=AtomicOp::StoreConditional;
            d.reservationId=token.reservationId; d.reservationEpoch=token.committedEpoch; d.operand=n+1;
            assert(ha.submit(sc)); a=drain(ha);
            assert(a.size()==1 && a[0].kind==AK::FetchMemory);
            ha.accept(event(EK::OwnerData,line,n,20000+n,payload(n)));
            a=drain(ha); assert(a.size()==1 && a[0].kind==AK::PersistMemory);
            ha.accept(event(EK::PersistenceComplete,line,n,20000+n));
            // Leave the successor's FetchMemory in the action queue.
            a.clear();
            while(ha.hasAction()) {
                auto action=ha.popAction();
                if(action.kind==AK::AtomicResult) assert(action.atomicResult.success && action.atomicResult.didWrite);
                else if(action.kind==AK::FetchMemory) { a.push_back(action); break; }
            }
            if(n<7) {
                assert(a.size()==1 && a[0].requestId==10001+n);
                // Recreate the one expected action via a transient retry.
                assert(ha.retryTransient(line,10001+n));
            }
        }
    }
    {
        using namespace cc::glob;
        auto ha=makeController();
        const uint64_t line=0x100000;
        ha.directoryForTest().setSharers(line,1);
        HAController::Request request(line,0,RK::Atomic,9001);
        auto &wire=request.atomicWire;
        wire.h.type=CoherenceMessageType::AtomicReq;
        wire.h.homeLinePa=line; wire.h.reqId=1;
        wire.b.atomicReq=UBAtomicReqBody{};
        wire.b.atomicReq.sessionId=101;
        wire.b.atomicReq.op=AtomicOp::FetchAdd; wire.b.atomicReq.operand=3;
        assert(ha.submit(request));
        auto a=drain(ha);
        assert(a.size()==1&&a[0].kind==AK::FetchOwner&&a[0].source==0);
        ha.accept(event(EK::OwnerData,line,0,9001,payload(7)));
        a=drain(ha);
        assert(a.size()==1&&a[0].kind==AK::PersistMemory);
        assert(decodeLE(a[0].data.bytes.data(),8)==10);
        assert(ha.busy(line));
        ha.accept(event(EK::PersistenceComplete,line,0,9001));
        a=drain(ha);
        assert(has(a,AK::AtomicResult,9001)&&!has(a,AK::GrantWrite,9001));
        assert(!ha.busy(line)&&ha.directory().sharers(line)==0);
        assert(ha.submit(request));
        a=drain(ha);
        assert(a.size()==1&&a[0].kind==AK::AtomicResult&&a[0].atomicResult.oldValue==7);
        CoherenceMessage ack; ack.h.srcNode=0;
        ack.b.atomicAck.sessionId=101; ack.b.atomicAck.retireThrough=1;
        ha.processAtomicAck(ack);
        assert(ha.submit(request));
        a=drain(ha);
        assert(a.size()==1&&a[0].atomicResult.status==AtomicStatus::StaleRequest);
    }
    testBitmapBudgets();
    testSelfRecallCannotBeReplacedByAnEarlyGrant();
    testSingletonAndMultiRead();
    testWriterBarrierAndAckQueueGating();
    testDifferentAddressConcurrencyAndBroadcast();
    testWritebackEvictAndPeerExit();
    testOverflowTransactionsAreTransient();
    testUnavailableRejectKeepsControllerLive();
    testMaskedWrites();
    testPartialWriteAtomicFallback();
    testOuterFenceRealCompletionAndNoncollectiveCut();
    testOuterFenceArrivalPublicationAndFilters();
    testOuterFenceDomainAndAtomicAck();
    std::cout << "ha_controller_reference_test: PASS\n";
    return 0;
}
