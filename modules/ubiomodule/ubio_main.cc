#include "protocol/P6Snapshot.hh"
/**
 * Standalone UBIO with real UBCCController.
 *
 * 网络侧约定：networksim 负责 bind，ubio 必须 connect。
 * 用法：
 *   ubio_main --gem5-ep=ipc:///tmp/ubio_n0 --net-ep=ipc:///tmp/networksim_m0_p1 --node=0
 */

#include "framework/iface/Message.hh"
#include "framework/iface/Port.hh"
#include "framework/iface/Log.hh"
#include "protocol/TracePerfPolicy.hh"
#include "protocol/NodeAddressMap.hh"
#include "configs/DsmSegment.hh"
#include "protocol/TestOnlyOrderDelivery.hh"
#include "protocol/TestOnlyOrderFaults.hh"
#include "modules/ubiomodule/UBCCController.hh"
#include "modules/ubiomodule/UpgradeWire.hh"
#include "modules/ubiomodule/BackstoreSchemaA.hh"
#include "modules/ubiomodule/BackstoreSchemaC.hh"
#include "modules/ubiomodule/BackstoreHostH64.hh"
#include "modules/ubiomodule/PeerExitCoordinator.hh"
#include "modules/hamodule/HAController.hh"

#include <algorithm>
#include <array>
#include <chrono>
#include <cerrno>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <iostream>
#include <limits>
#include <map>
#include <memory>
#include <sstream>
#include <string>
#include <thread>
#include <tuple>
#include <vector>

#include <sys/random.h>
#include <unistd.h>

using namespace framework;
using namespace cc::glob;

namespace
{

std::string
jsonQuote(const char *text)
{
    std::string out = "\"";
    for (const unsigned char c : std::string(text ? text : "")) {
        switch (c) {
          case '\\': out += "\\\\"; break;
          case '"': out += "\\\""; break;
          case '\n': out += "\\n"; break;
          case '\r': out += "\\r"; break;
          case '\t': out += "\\t"; break;
          default:
            if (c < 0x20) {
                char escaped[7];
                std::snprintf(escaped, sizeof(escaped), "\\u%04x", c);
                out += escaped;
            } else {
                out += static_cast<char>(c);
            }
        }
    }
    out += '"';
    return out;
}

std::string
argvJson(int argc, char **argv)
{
    std::string out = "[";
    for (int i = 0; i < argc; ++i) {
        if (i) out += ',';
        out += jsonQuote(argv[i]);
    }
    out += ']';
    return out;
}

const char *
envOrEmpty(const char *name)
{
    const char *value = std::getenv(name);
    return value ? value : "";
}

bool
isUbccIngress(CoherenceMessageType t)
{
    switch (t) {
      case CoherenceMessageType::ReadReq:
      case CoherenceMessageType::WritebackReq:
      case CoherenceMessageType::EvictReq:
      case CoherenceMessageType::UpgradeReq:
      case CoherenceMessageType::UpgradeDoneReq:
      case CoherenceMessageType::ClearReq:
      case CoherenceMessageType::RecallResp:
      case CoherenceMessageType::InvalidateAck:
      case CoherenceMessageType::QueryLineMetaReq:
      case CoherenceMessageType::HomeWritebackNotify:
      case CoherenceMessageType::HAPermissionReq:
      case CoherenceMessageType::HAPermissionAck:
      case CoherenceMessageType::HAPresenceProbeResp:
      case CoherenceMessageType::AtomicReq:
      case CoherenceMessageType::AtomicAck:
      case CoherenceMessageType::ReservationReleaseReq:
      case CoherenceMessageType::OuterFenceReq:
        return true;
      default:
        return false;
    }
}

bool
isGem5Ingress(CoherenceMessageType t)
{
    switch (t) {
      case CoherenceMessageType::RecallReq:
      case CoherenceMessageType::InvalidateReq:
      case CoherenceMessageType::ReadResp:
      case CoherenceMessageType::WritebackResp:
      case CoherenceMessageType::EvictResp:
      case CoherenceMessageType::UpgradeResp:
      case CoherenceMessageType::UpgradeDoneResp:
      case CoherenceMessageType::ClearResp:
      case CoherenceMessageType::UpgradeAckNotify:
      case CoherenceMessageType::QueryLineMetaResp:
      case CoherenceMessageType::HAPermissionResp:
      case CoherenceMessageType::HAPresenceProbeReq:
      case CoherenceMessageType::AtomicResp:
      case CoherenceMessageType::ReservationReleaseResp:
      case CoherenceMessageType::OuterFenceResp:
      case CoherenceMessageType::AtomicAck:
      case CoherenceMessageType::HAPermissionAck:
        return true;
      default:
        return false;
    }
}

// HA mode deliberately constructs neither UBCCController nor
// UbioBackstoreHost. Reject legacy request/response pairs without touching
// either object. One-way notifications and unknown types return false so the
// dispatch site can emit an explicit fatal diagnostic.
bool
buildHaLegacyReject(const CoherenceMessage &request, int nid, int sid,
                    CoherenceMessage &response)
{
    response.h.srcNode = nid;
    response.h.srcSocket = sid;
    response.h.dstNode = request.h.srcNode;
    response.h.dstSocket = request.h.srcSocket;
    response.h.homeNode = nid;
    response.h.homeSocket = sid;
    response.h.requesterNode = request.h.requesterNode;
    response.h.homeLinePa = request.h.homeLinePa;
    response.h.localLinePa = request.h.localLinePa;
    response.h.epoch = request.h.epoch;
    response.h.reqId = request.h.reqId;

    switch (request.h.type) {
      case CoherenceMessageType::ReadReq:
        response.h.type = CoherenceMessageType::ReadResp;
        response.h.flags = static_cast<uint32_t>(CFLAG_BUSY);
        response.b.readResp.grantType = -1;
        response.b.readResp.dataSource =
            static_cast<int8_t>(GrantDataSource::NoData);
        return true;
      case CoherenceMessageType::WritebackReq:
        response.h.type = CoherenceMessageType::WritebackResp;
        response.b.writebackResp.success = false;
        return true;
      case CoherenceMessageType::EvictReq:
        response.h.type = CoherenceMessageType::EvictResp;
        response.b.evictResp.success = false;
        return true;
      case CoherenceMessageType::UpgradeReq:
        response.h.type = CoherenceMessageType::UpgradeResp;
        response.h.flags = static_cast<uint32_t>(CFLAG_BUSY);
        response.b.upgradeResp.upgradeTargetMask = 0;
        response.b.upgradeResp.committedEpoch = request.h.epoch;
        return true;
      case CoherenceMessageType::UpgradeDoneReq:
        response.h.type = CoherenceMessageType::UpgradeDoneResp;
        response.b.upgradeDoneResp.accepted = false;
        return true;
      case CoherenceMessageType::ClearReq:
        response.h.type = CoherenceMessageType::ClearResp;
        response.b.clearResp.accepted = false;
        return true;
      case CoherenceMessageType::QueryLineMetaReq:
        response.h.type = CoherenceMessageType::QueryLineMetaResp;
        response.b.queryLineMetaResp.found = false;
        response.b.queryLineMetaResp.epoch = 0;
        response.b.queryLineMetaResp.ownerNode = -1;
        return true;
      default:
        return false;
    }
}

// ── Debug fault injection (ubio-side, multi-process split) ──────────
// Re-wires the fault injection that previously lived in gem5's UBIOModule
// (removed during decoupling). Rules are passed via --fault-rules=, with one
// or more rules separated by ';'. Each rule:
//   name:type:src:dst:pa:action[:delayTicks[:matchCount]]
// action ∈ {drop, dup, delay, reorder}. Matching messages emit explicit
// UBFAULT load, trigger, and (for buffered actions) delivery events.
enum class UbioFaultAction { Drop, Duplicate, Delay, Reorder };
enum class PeerExitFaultMatch { Both, Notify, Ack };

struct UbioFaultRule {
    std::string name;
    CoherenceMessageType matchType = CoherenceMessageType::ReadReq;
    bool matchAnyType = false;          // matchType==ReadReq used as wildcard
    PeerExitFaultMatch peerExitMatch = PeerExitFaultMatch::Both;
    int matchSrc = -1;
    int matchDst = -1;
    uint64_t matchPa = 0;
    UbioFaultAction action = UbioFaultAction::Duplicate;
    uint64_t delayTicks = 0;
    int matchCount = 0;                 // 0 = unlimited
    int firedCount = 0;
};

const char *
faultActionName(UbioFaultAction action)
{
    switch (action) {
      case UbioFaultAction::Drop:      return "Drop";
      case UbioFaultAction::Duplicate: return "Duplicate";
      case UbioFaultAction::Delay:     return "Delay";
      case UbioFaultAction::Reorder:   return "Reorder";
    }
    return "Unknown";
}

bool
parseMsgTypeName(const std::string &s, CoherenceMessageType &type,
                 PeerExitFaultMatch &peerExitMatch)
{
    static const std::map<std::string, CoherenceMessageType> m = {
        {"ReadReq", CoherenceMessageType::ReadReq},
        {"ReadResp", CoherenceMessageType::ReadResp},
        {"RecallReq", CoherenceMessageType::RecallReq},
        {"RecallResp", CoherenceMessageType::RecallResp},
        {"AtomicReq", CoherenceMessageType::AtomicReq},
        {"AtomicResp", CoherenceMessageType::AtomicResp},
        {"AtomicAck", CoherenceMessageType::AtomicAck},
        {"OuterFenceReq", CoherenceMessageType::OuterFenceReq},
        {"OuterFenceResp", CoherenceMessageType::OuterFenceResp},
        {"ReservationReleaseReq", CoherenceMessageType::ReservationReleaseReq},
        {"ReservationReleaseResp", CoherenceMessageType::ReservationReleaseResp},
        {"HAPermissionReq", CoherenceMessageType::HAPermissionReq},
        {"HAPermissionResp", CoherenceMessageType::HAPermissionResp},
        {"HAPermissionAck", CoherenceMessageType::HAPermissionAck},
        {"HAPresenceProbeReq", CoherenceMessageType::HAPresenceProbeReq},
        {"HAPresenceProbeResp", CoherenceMessageType::HAPresenceProbeResp},
        {"InvalidateReq", CoherenceMessageType::InvalidateReq},
        {"InvalidateAck", CoherenceMessageType::InvalidateAck},
        {"WritebackReq", CoherenceMessageType::WritebackReq},
        {"WritebackResp", CoherenceMessageType::WritebackResp},
        {"EvictReq", CoherenceMessageType::EvictReq},
        {"EvictResp", CoherenceMessageType::EvictResp},
        {"UpgradeReq", CoherenceMessageType::UpgradeReq},
        {"UpgradeResp", CoherenceMessageType::UpgradeResp},
        {"UpgradeDoneReq", CoherenceMessageType::UpgradeDoneReq},
        {"UpgradeDoneResp", CoherenceMessageType::UpgradeDoneResp},
        {"ClearReq", CoherenceMessageType::ClearReq},
        {"ClearResp", CoherenceMessageType::ClearResp},
        {"UpgradeAckNotify", CoherenceMessageType::UpgradeAckNotify},
        {"QueryLineMetaReq", CoherenceMessageType::QueryLineMetaReq},
        {"QueryLineMetaResp", CoherenceMessageType::QueryLineMetaResp},
        {"HomeWritebackNotify", CoherenceMessageType::HomeWritebackNotify},
        {"BarrierReached", CoherenceMessageType::BarrierReached},
        {"BarrierRelease", CoherenceMessageType::BarrierRelease},
        {"MetaRNFReadReq", CoherenceMessageType::MetaRNFReadReq},
        {"MetaRNFReadResp", CoherenceMessageType::MetaRNFReadResp},
        {"MetaRNFWriteReq", CoherenceMessageType::MetaRNFWriteReq},
        {"MetaRNFWriteResp", CoherenceMessageType::MetaRNFWriteResp},
        {"MetaRNFLineReadReq", CoherenceMessageType::MetaRNFLineReadReq},
        {"MetaRNFLineReadResp", CoherenceMessageType::MetaRNFLineReadResp},
        {"MetaRNFLineWriteReq", CoherenceMessageType::MetaRNFLineWriteReq},
        {"MetaRNFLineWriteResp", CoherenceMessageType::MetaRNFLineWriteResp},
        {"PeerExit", CoherenceMessageType::PeerExit},
        {"PeerExitNotify", CoherenceMessageType::PeerExit},
        {"PeerExitAck", CoherenceMessageType::PeerExit},
    };
    auto it = m.find(s);
    if (it == m.end()) return false;
    type = it->second;
    if (s == "PeerExitNotify") peerExitMatch = PeerExitFaultMatch::Notify;
    if (s == "PeerExitAck") peerExitMatch = PeerExitFaultMatch::Ack;
    return true;
}

bool
parseIntField(const std::string &s, int &value)
{
    if (s.empty()) return false;
    errno = 0;
    char *end = nullptr;
    long parsed = std::strtol(s.c_str(), &end, 10);
    if (errno == ERANGE || end == s.c_str() || *end != '\0' ||
        parsed < std::numeric_limits<int>::min() ||
        parsed > std::numeric_limits<int>::max()) {
        return false;
    }
    value = static_cast<int>(parsed);
    return true;
}

bool
parseUint64Field(const std::string &s, int base, uint64_t &value)
{
    if (s.empty() || s[0] == '-') return false;
    errno = 0;
    char *end = nullptr;
    unsigned long long parsed = std::strtoull(s.c_str(), &end, base);
    if (errno == ERANGE || end == s.c_str() || *end != '\0') return false;
    value = static_cast<uint64_t>(parsed);
    return true;
}

uint64_t
peerExitIntervalFromEnv(const char *name, uint64_t defaultValue,
                        uint64_t minValue, uint64_t maxValue)
{
    const char *env = std::getenv(name);
    if (!env || !*env)
        return defaultValue;
    uint64_t value = 0;
    if (!parseUint64Field(env, 10, value) || value < minValue ||
        value > maxValue) {
        LogError("UBIO", "[UBIO-FATAL] {}='{}' must be in [{},{}] ms",
                 name, env, minValue, maxValue);
        std::exit(1);
    }
    return value;
}

bool
logPeerExitAttempt(uint64_t attempt)
{
    // Preserve proof of the first retry (attempt=2), then logarithmically
    // bound output during prolonged transient failures.
    return attempt != 0 && (attempt & (attempt - 1)) == 0;
}

uint64_t
peerExitNonce(int node, int socket)
{
    uint64_t value = 0;
    size_t received = 0;
    while (received < sizeof(value)) {
        const ssize_t count = getrandom(
            reinterpret_cast<unsigned char *>(&value) + received,
            sizeof(value) - received, 0);
        if (count > 0) {
            received += static_cast<size_t>(count);
            continue;
        }
        if (count < 0 && errno == EINTR)
            continue;
        LogError("UBIO", "[UBIO-FATAL] getrandom failed for PeerExit nonce "
                 "local={}:{} errno={}", node, socket, errno);
        std::exit(1);
    }
    return value == 0 ? 1 : value;
}

std::vector<UbioFaultRule> g_faultRules;
struct OrderInjection {
    uint64_t round = 0, argument = 0, delay = 20000001;
    uint32_t node = 0, cpu = 0;
    uint64_t session = 0;
    uint64_t epoch = 0, generation = 0;
    uint32_t context = 0;
    bool publication = false;
    CoherenceMessageType wire = CoherenceMessageType::ReadReq;
    bool wireDelay = false, dropAck = false;
    bool closed = false;
    uint16_t requesterSocket = 0;
    bool bound = false;
    uint64_t targetSeq = 0, targetGeneration = 0, targetReq = 0, targetMask = 0;
};
static std::deque<OrderInjection> g_orderInjections;
using OrderInjectionStream = std::tuple<uint16_t, uint16_t, uint64_t, uint32_t, uint32_t>;
using OrderInjectionKey = std::tuple<OrderInjectionStream, uint64_t>;
struct OrderInjectionRecord { uint64_t through = 0, argument = 0, round = 0, epoch = 0; bool accepted = false, closed = false; };
static std::map<OrderInjectionKey, OrderInjectionRecord> g_orderInjectionRetired;
static std::map<OrderInjectionStream, OrderInjectionRecord> g_orderInjectionWatermark;
static cc::testonly::Delivery *g_testDelivery = nullptr;
static uint64_t *g_testObservations = nullptr;

void initTestOnlyDelivery(uint64_t session)
{
    if (!cc::testonly::enabled() || g_testDelivery) return;
    const char *ipc = std::getenv("E2E_IPC_DIR");
    const char *n = std::getenv("M1_NUM_NODES");
    if (!ipc || !n) return;
    const unsigned nodes = std::strtoul(n, nullptr, 0);
    g_testDelivery = cc::testonly::mapDelivery(ipc, session, nodes);
    const auto path = std::string(ipc) + "/order-observation-" + std::to_string(session);
    const int fd = ::open(path.c_str(), O_RDWR);
    if (fd < 0) return;
    void *p = ::mmap(nullptr, nodes * 4 * 2 * sizeof(uint64_t),
                     PROT_READ, MAP_SHARED, fd, 0);
    ::close(fd);
    if (p != MAP_FAILED) g_testObservations = static_cast<uint64_t *>(p);
}

bool matchesOrderInjection(const OrderInjection &injection, const cc::order::Stamp &order,
                           uint64_t pa = 0)
{
    if (!order.seq || cc::order::injectionEpoch(order) != injection.epoch ||
        order.stream.session != injection.session || order.stream.cpu != injection.cpu ||
        order.stream.context != injection.context || order.stream.generation < injection.generation)
        return false;
    const auto line = pa & 0x7ffffc0ULL;
    return !pa || ((injection.argument & 0x100) ?
        (line == 0x280000 || line == 0x281000) :
        line == cc::testonly::targetOffset(injection.argument));
}

bool armOrderInjection(const CoherenceMessage &request, int node, int socket,
                       uint64_t tick, CoherenceMessage &response, bool haMode = false)
{
    if (!(request.h.flags & CFLAG_ORDER_INJECT)) return false;
    const auto &b = request.b.outerFenceReq;
    const auto &stream = b.fence.stream;
    response.h = request.h;
    response.h.type = CoherenceMessageType::OuterFenceResp;
    response.h.srcNode = node; response.h.srcSocket = socket;
    response.h.dstNode = request.h.srcNode; response.h.dstSocket = request.h.srcSocket;
    response.b.outerFenceResp = UBOuterFenceRespBody{};
    response.b.outerFenceResp.fence = b.fence;
    const OrderInjectionStream base{request.h.srcNode, request.h.srcSocket, stream.session,
                                   stream.cpu, stream.context};
    const uint64_t epoch = b.retireThrough;
    const OrderInjectionKey key{base, epoch};
    // A close is an explicit requester receipt emitted after fence RETURN.
    // Never expire on a tick, generation advance, or next ARM.
    if (b.reserved[0] == 1 && b.fence.id == UINT64_MAX) {
        const auto armed = g_orderInjectionRetired.find(key);
        if (b.reserved[1] != 1 || armed == g_orderInjectionRetired.end() ||
            !armed->second.accepted || armed->second.round != b.fence.cut ||
            armed->second.argument != b.acceptedCount) return true;
        for (auto &i : g_orderInjections) {
            if (i.session != stream.session || i.node != request.h.srcNode ||
                i.cpu != stream.cpu || i.context != stream.context || i.epoch != epoch ||
                i.round != b.fence.cut || i.generation != stream.generation) continue;
            // The completed round proves this entry may be expired, but a real
            // target ACK can still arrive until the next round's ARM. Keep it
            // live for that window; expiry is emitted only when a newer round
            // actually begins.
            i.closed = true;
        }
        g_orderInjectionRetired.erase(key);
        auto last = g_orderInjectionWatermark.find(base);
        if (last != g_orderInjectionWatermark.end() && last->second.epoch == epoch)
            last->second.closed = true;
        response.b.outerFenceResp.accepted = 1;
        return true;
    }
    auto previous = g_orderInjectionRetired.find(key);
    if (previous != g_orderInjectionRetired.end() && request.h.reqId <= previous->second.through) {
        response.b.outerFenceResp.accepted = previous->second.accepted &&
            previous->second.argument == b.acceptedCount && previous->second.round == b.fence.cut;
        return true;
    }
    // A newer ARM proves every earlier round-scoped entry that already saw its
    // own fence RETURN is armed-not-triggered. Never expire a live round.
    for (auto i = g_orderInjections.begin(); i != g_orderInjections.end();) {
        if (!i->closed || i->round >= b.fence.cut || i->session != stream.session ||
            i->node != request.h.srcNode || i->cpu != stream.cpu ||
            i->context != stream.context) {
            ++i; continue;
        }
        LogInfo("UBIO", "[ORDER-INJECT] phase=EXPIRED home={}:{} session={} node={} cpu={} "
            "round={} argument={} epoch={} afterReturn=1 reason=armed-not-triggered tick={}",
            node, socket, i->session, i->node, i->cpu, i->round, i->argument, i->epoch, tick);
        i = g_orderInjections.erase(i);
    }
    OrderInjection injection;
    injection.round = b.fence.cut; injection.argument = b.acceptedCount;
    injection.node = request.h.srcNode; injection.cpu = stream.cpu; injection.session = stream.session;
    injection.context = stream.context; injection.generation = stream.generation; injection.epoch = epoch;
    injection.requesterSocket = request.h.srcSocket;
    initTestOnlyDelivery(stream.session);
    const auto argument = b.acceptedCount;
    const unsigned profile = unsigned((argument >> 4) & 15);
    const unsigned capacity = unsigned(argument & 15);
    const auto last = g_orderInjectionWatermark.find(base);
    const bool fresh = last == g_orderInjectionWatermark.end() ||
        (epoch > last->second.epoch && last->second.closed);
    // Fresh reqId for the same active epoch/config is an idempotent ARM too.
    if (previous != g_orderInjectionRetired.end() && previous->second.accepted &&
        previous->second.argument == argument && previous->second.round == b.fence.cut) {
        previous->second.through = request.h.reqId;
        response.b.outerFenceResp.accepted = 1;
        return true;
    }
    const bool valid = fresh && epoch && b.version == 1 && request.h.reqId && !b.fence.id &&
        !b.terminalEvidence && ((argument >= 1 && argument <= 4) ||
        ((argument & ~uint64_t{0x1ff}) == 0 && (argument & 0x100) && profile <= 2 &&
         (capacity == 0 || capacity == 1 || capacity == 2)));
    if (!valid || g_orderInjections.size() >= 256 ||
        (previous == g_orderInjectionRetired.end() && g_orderInjectionRetired.size() >= 256) ||
        (last == g_orderInjectionWatermark.end() && g_orderInjectionWatermark.size() >= 256)) {
        if (g_orderInjectionRetired.size() < 256)
            g_orderInjectionRetired[key] = {request.h.reqId, argument, b.fence.cut, epoch, false, false};
        LogInfo("UBIO", "[ORDER-INJECT] phase=REJECTED home={}:{} session={} node={} cpu={} "
            "round={} argument={} epoch={} reqId={} depth={} reason=perturbation-not-armed tick={}",
            node, socket, stream.session, request.h.srcNode, stream.cpu, b.fence.cut,
            argument, epoch, request.h.reqId, g_orderInjections.size(), tick);
        return true;
    }
    if (argument == 1) injection.publication = true;
    if (argument == 2) { injection.wireDelay = true; injection.wire = CoherenceMessageType::InvalidateAck; }
    if (argument == 3) { injection.wireDelay = true; injection.wire = CoherenceMessageType::ClearReq; }
    if (argument == 4) {
        injection.wireDelay = true;
        // Both protocols have a real requester-install completion: HA names it
        // InstallAck, UBCC names it Clear. Do not synthesize an HA packet in UBCC.
        injection.wire = haMode ? CoherenceMessageType::HAPermissionAck : CoherenceMessageType::ClearReq;
    }
    if (argument & 0x100) {
        if (profile == 1) { injection.wireDelay = true; injection.wire = CoherenceMessageType::WritebackReq; }
        if (profile == 2) injection.dropAck = true;
    }
    // Per-PE protocol control IDs are monotonic. Retain one compact dedupe
    // watermark per live PE/session instead of one entry per injection round.
    g_orderInjectionRetired[key] = {request.h.reqId, argument, b.fence.cut, epoch, true, false};
    g_orderInjectionWatermark[base] = g_orderInjectionRetired[key];
    if (injection.publication || injection.wireDelay || injection.dropAck)
        g_orderInjections.push_back(injection);
    response.b.outerFenceResp.accepted = 1;
    LogInfo("UBIO", "[ORDER-INJECT] phase=ARM home={}:{} tick={} session={} node={} cpu={} "
        "round={} argument={} reqId={}", node, socket, tick, stream.session,
        request.h.srcNode, stream.cpu, b.fence.cut, argument, request.h.reqId);
    return true;
}

// ── Delayed message queue (3.3 reorder + 4.6 delay real) ──────────────
struct DelayedMsg {
    uint64_t fireTick;          // tick when this message should be delivered
    CoherenceMessage coh;       // the buffered message
    bool fromNetwork;           // original ingress direction
    int faultCopies;            // copies to apply at delivery time
    std::string ruleName;       // triggering rule, retained for delivery event
    UbioFaultAction action;     // original buffered action
    uint64_t deliveryEpoch = 0, deliveryStart = 0, arrivalTick = 0;
    uint32_t deliveryNode = 0, deliveryCpu = 0;
};
static std::deque<DelayedMsg> g_delayedQueue;

void
parseFaultRules(const std::string &all, int localNode)
{
    if (all.empty()) return;
    size_t start = 0;
    while (start < all.size()) {
        size_t semi = all.find(';', start);
        std::string rule_str = all.substr(start, semi == std::string::npos
                                          ? std::string::npos : semi - start);
        start = (semi == std::string::npos) ? all.size() : semi + 1;
        if (rule_str.empty()) continue;

        std::vector<std::string> parts;
        size_t pos = 0, next = 0;
        while ((next = rule_str.find(':', pos)) != std::string::npos) {
            parts.push_back(rule_str.substr(pos, next - pos));
            pos = next + 1;
        }
        parts.push_back(rule_str.substr(pos));
        if (parts.size() < 6) {
            LogWarn("UBIO", "[UBFAULT-LOAD] malformed rule='{}' "
                    "error=too_few_fields — skipping",
                    rule_str);
            continue;
        }
        UbioFaultRule r;
        r.name = parts[0];
        r.matchAnyType = (parts[1] == "*" || parts[1] == "any");
        if (!r.matchAnyType &&
            !parseMsgTypeName(parts[1], r.matchType, r.peerExitMatch)) {
            LogWarn("UBIO", "[UBFAULT-LOAD] malformed rule='{}' "
                    "error=unknown_type type='{}' — skipping",
                    rule_str, parts[1]);
            continue;
        }
        if (!parts[2].empty() && !parseIntField(parts[2], r.matchSrc)) {
            LogWarn("UBIO", "[UBFAULT-LOAD] malformed rule='{}' "
                    "error=invalid_src value='{}' — skipping",
                    rule_str, parts[2]);
            continue;
        }
        if (!parts[3].empty() && !parseIntField(parts[3], r.matchDst)) {
            LogWarn("UBIO", "[UBFAULT-LOAD] malformed rule='{}' "
                    "error=invalid_dst value='{}' — skipping",
                    rule_str, parts[3]);
            continue;
        }
        if (!parts[4].empty() && !parseUint64Field(parts[4], 0, r.matchPa)) {
            LogWarn("UBIO", "[UBFAULT-LOAD] malformed rule='{}' "
                    "error=invalid_pa value='{}' — skipping",
                    rule_str, parts[4]);
            continue;
        }
        const std::string &a = parts[5];
        if (a == "drop" || a == "Drop") r.action = UbioFaultAction::Drop;
        else if (a == "dup" || a == "Dup" || a == "duplicate" ||
                 a == "Duplicate") r.action = UbioFaultAction::Duplicate;
        else if (a == "delay" || a == "Delay") {
            r.action = UbioFaultAction::Delay;
        } else if (a == "reorder" || a == "Reorder") {
            r.action = UbioFaultAction::Reorder;
        } else {
            LogWarn("UBIO", "[UBFAULT-LOAD] malformed rule='{}' "
                    "error=unknown_action action='{}' — skipping",
                    rule_str, a);
            continue;
        }
        if (r.action == UbioFaultAction::Delay ||
            r.action == UbioFaultAction::Reorder) {
            r.delayTicks = 1000;
            if (parts.size() > 6 && !parts[6].empty() &&
                !parseUint64Field(parts[6], 10, r.delayTicks)) {
                LogWarn("UBIO", "[UBFAULT-LOAD] malformed rule='{}' "
                        "error=invalid_delay value='{}' — skipping",
                        rule_str, parts[6]);
                continue;
            }
        } else if (parts.size() > 6 && !parts[6].empty()) {
            uint64_t ignoredDelay = 0;
            if (!parseUint64Field(parts[6], 10, ignoredDelay)) {
                LogWarn("UBIO", "[UBFAULT-LOAD] malformed rule='{}' "
                        "error=invalid_delay value='{}' — skipping",
                        rule_str, parts[6]);
                continue;
            }
        }
        if (!r.matchAnyType &&
            r.matchType == CoherenceMessageType::PeerExit &&
            (r.action == UbioFaultAction::Delay ||
             r.action == UbioFaultAction::Reorder)) {
            LogWarn("UBIO", "[UBFAULT-LOAD] malformed rule='{}' "
                    "error=peer_exit_requires_wall_clock_fault — skipping",
                    rule_str);
            continue;
        }
        if (parts.size() > 7 && !parts[7].empty() &&
            !parseIntField(parts[7], r.matchCount)) {
            LogWarn("UBIO", "[UBFAULT-LOAD] malformed rule='{}' "
                    "error=invalid_count value='{}' — skipping",
                    rule_str, parts[7]);
            continue;
        }
        if (r.matchCount < 0) {
            LogWarn("UBIO", "[UBFAULT-LOAD] malformed rule='{}' "
                    "error=invalid_count value='{}' — skipping",
                    rule_str, parts[7]);
            continue;
        }
        if (r.matchDst >= 0 && r.matchDst != localNode) continue;
        g_faultRules.push_back(r);
        LogInfo("UBIO", "[UBFAULT-LOAD] rule='{}' name='{}' type={} src={} "
                "dst={} action={} count={} pa=0x{:x} delayTicks={}",
                r.name, r.name, parts[1], r.matchSrc, r.matchDst,
                faultActionName(r.action), r.matchCount, r.matchPa,
                r.delayTicks);
    }
}

void
insertDelayed(DelayedMsg dm)
{
    panic_if(g_delayedQueue.size() >= 8192,
             "fault-injection delayed queue full reqId={}", dm.coh.h.reqId);
    auto pos = std::upper_bound(
        g_delayedQueue.begin(), g_delayedQueue.end(), dm.fireTick,
        [](uint64_t fireTick, const DelayedMsg &queued) {
            return fireTick < queued.fireTick;
        });
    g_delayedQueue.insert(pos, std::move(dm));
}

// Returns number of times the message should be processed:
//   0 = drop, 1 = normal, 2 = duplicate. Emits [UBFAULT] on a match.
// For Delay/Reorder actions, enqueues to g_delayedQueue and returns 0.
int
applyUbioFault(const CoherenceMessage &coh, int nid, uint64_t currentTick,
                bool fromNetwork)
{
    // Exact retransmissions cannot bypass a held real target. One buffered
    // original is sufficient; reliable protocol retries retain their identity.
    if (cc::testonly::enabled()) for (const auto &d : g_delayedQueue) {
        if (d.deliveryEpoch && coh.h.type == d.coh.h.type &&
            coh.h.reqId == d.coh.h.reqId && coh.h.srcNode == d.coh.h.srcNode &&
            coh.h.srcSocket == d.coh.h.srcSocket && coh.h.dstNode == d.coh.h.dstNode &&
            coh.h.dstSocket == d.coh.h.dstSocket && coh.h.homeLinePa == d.coh.h.homeLinePa &&
            cc::order::sameStamp(coh.h.order, d.coh.h.order) &&
            cc::order::injectionEpoch(coh.h.order) == d.deliveryEpoch) return 0;
    }
    for (auto i = g_orderInjections.begin(); i != g_orderInjections.end(); ++i) {
        if (!i->wireDelay || i->wire != coh.h.type) continue;
        if (!matchesOrderInjection(*i, coh.h.order, coh.h.homeLinePa)) continue;
        if (coh.h.type == CoherenceMessageType::ClearReq &&
            (coh.h.srcNode != i->node || coh.h.srcSocket != i->requesterSocket)) continue;
        // InvalidateAck's source is the invalidated sharer, not the requester.
        // Its immutable parent stamp/line/reqId was bound by the real fanout.
        if (coh.h.type == CoherenceMessageType::InvalidateAck &&
            (coh.h.dstNode != nid || coh.h.homeNode != nid)) continue;
        if (coh.h.type == CoherenceMessageType::InvalidateAck &&
            (!i->bound || i->targetReq != coh.h.reqId || i->targetSeq != coh.h.order.seq ||
             i->targetGeneration != coh.h.order.stream.generation ||
             !(i->targetMask & (1ULL << coh.h.srcNode)))) continue;
        const auto injection = *i;
        g_orderInjections.erase(i);
        const bool handshake = cc::testonly::enabled() && g_testDelivery && g_testObservations &&
            cc::testonly::load(g_testDelivery[injection.node * 4 + injection.cpu].epoch) == injection.epoch;
        DelayedMsg dm{handshake ? currentTick : currentTick + injection.delay,
                     coh, fromNetwork, 1, "order-dynamic", UbioFaultAction::Delay};
        if (handshake) {
            dm.deliveryEpoch = injection.epoch; dm.arrivalTick = currentTick;
            dm.deliveryNode = injection.node; dm.deliveryCpu = injection.cpu;
            cc::testonly::store(g_testDelivery[injection.node * 4 + injection.cpu].arrived, 1);
        }
        insertDelayed(std::move(dm));
        LogInfo("UBIO", "[ORDER-INJECT] phase=TRIGGER home={} session={} node={} cpu={} "
            "round={} argument={} type={} reqId={} tick={} delay={} contextGeneration={} orderSeq={} epoch={}", nid,
            injection.session, injection.node, injection.cpu, injection.round,
            injection.argument, coherenceMsgTypeName(coh.h.type), coh.h.reqId,
            currentTick, injection.delay, coh.h.order.stream.generation,
            coh.h.order.seq, injection.epoch);
        return 0;
    }
    if (g_faultRules.empty()) return 1;
    int copies = 1;
    for (auto &r : g_faultRules) {
        if (const char *selectedId = std::getenv("P6_FAULT_REQ_ID")) {
            uint64_t parsedId = 0;
            if (!parseUint64Field(selectedId, 0, parsedId) || parsedId != coh.h.reqId)
                continue;
        }
        if (r.matchCount > 0 && r.firedCount >= r.matchCount) continue;
        if (!r.matchAnyType && r.matchType != coh.h.type) continue;
        if (!r.matchAnyType && coh.h.type == CoherenceMessageType::PeerExit) {
            const bool isAck =
                (coh.h.flags & static_cast<uint32_t>(CFLAG_PEER_EXIT_ACK)) != 0;
            if (r.peerExitMatch == PeerExitFaultMatch::Notify && isAck) continue;
            if (r.peerExitMatch == PeerExitFaultMatch::Ack && !isAck) continue;
        }
        if (r.matchSrc >= 0 && r.matchSrc != (int)coh.h.srcNode) continue;
        if (r.matchDst >= 0 && r.matchDst != (int)coh.h.dstNode) continue;
        if (r.matchPa != 0 && r.matchPa != coh.h.homeLinePa) continue;
        // reason=1 is emitted only by clear_profile=lossless-oneway. Such a
        // run explicitly assumes eventual delivery and has no requester-side
        // retransmission/recovery path, so fault injection must not weaken the
        // Clear channel (including delay/reorder experiments).
        if (coh.h.type == CoherenceMessageType::ClearReq &&
            coh.b.clearReq.reason == 1) {
            LogWarn("UBIO", "[UBFAULT-REJECT] rule='{}' type=ClearReq "
                    "reqId={} reason=lossless-oneway", r.name, coh.h.reqId);
            continue;
        }
        const char *tn = coherenceMsgTypeName(coh.h.type);
        if (coh.h.type == CoherenceMessageType::PeerExit &&
            (r.action == UbioFaultAction::Delay ||
             r.action == UbioFaultAction::Reorder)) {
            LogWarn("UBIO", "[UBFAULT-SKIP] node={} rule='{}' action={} "
                    "type={} src={} dst={} exitId={} currentTick={} "
                    "warning=peer_exit_wall_clock_protocol_cannot_use_sim_tick "
                    "— injection skipped",
                    nid, r.name, faultActionName(r.action),
                    (coh.h.flags & static_cast<uint32_t>(CFLAG_PEER_EXIT_ACK))
                        ? "PeerExitAck" : "PeerExitNotify",
                    coh.h.srcNode, coh.h.dstNode, coh.h.reqId, currentTick);
            continue;
        }
        uint64_t fireTick = currentTick;
        if ((r.action == UbioFaultAction::Delay ||
             r.action == UbioFaultAction::Reorder) &&
            r.delayTicks > std::numeric_limits<uint64_t>::max() - currentTick) {
            LogWarn("UBIO", "[UBFAULT-TRIGGER] node={} rule='{}' action={} "
                    "type={} src={} dst={} pa=0x{:x} reqId={} matchCount={} "
                    "firedCount={} delayTicks={} currentTick={} "
                    "error=fire_tick_overflow — injection skipped",
                    nid, r.name, faultActionName(r.action), tn, coh.h.srcNode,
                    coh.h.dstNode, coh.h.homeLinePa, coh.h.reqId, r.matchCount,
                    r.firedCount, r.delayTicks, currentTick);
            continue;
        }
        if (r.action == UbioFaultAction::Delay ||
            r.action == UbioFaultAction::Reorder) {
            fireTick = currentTick + r.delayTicks;
        }
        r.firedCount++;
        LogWarn("UBIO", "[UBFAULT-TRIGGER] node={} rule='{}' action={} "
                "type={} src={} dst={} pa=0x{:x} reqId={} matchCount={} "
                "firedCount={} delayTicks={} fireTick={} currentTick={}",
                nid, r.name, faultActionName(r.action), tn, coh.h.srcNode,
                coh.h.dstNode, coh.h.homeLinePa, coh.h.reqId, r.matchCount,
                r.firedCount, r.delayTicks, fireTick, currentTick);
        switch (r.action) {
          case UbioFaultAction::Drop:
            copies = 0;
            break;
          case UbioFaultAction::Duplicate:
            copies = 2;
            break;
          case UbioFaultAction::Delay:
            // 4.6: real delay — enqueue to delayed queue, drop original copy
            insertDelayed({fireTick, coh, fromNetwork, 1, r.name, r.action});
            copies = 0;
            break;
          case UbioFaultAction::Reorder:
            // 3.3: reorder — buffer and deliver after delayTicks
            insertDelayed({fireTick, coh, fromNetwork, 1, r.name, r.action});
            copies = 0;
        }
    }
    return copies;
}

// Socket-plane addressing: each (node, socket) pair is a distinct ubio process
// = network module. Global module id encodes both. With num_sockets=1 this
// degenerates to gid == node (legacy per-node behavior).
static int g_numSockets = 1;
static int g_numNodes = 3;
static ResidentDirConfig g_rdcfg;    // may be overridden by argv
static uint64_t g_dramDelayPs = 0;   // argv --dram-delay-ps= override
static uint64_t g_dsmDataDelayPs = 68000;
static bool g_batchRs = true;        // argv --batch-rs= override
static bool g_evidenceEvents = false;
static ResidentOverflowPolicy g_overflowPolicy = ResidentOverflowPolicy::Spill;
static bool g_debugUbioPerf = false;  // [DEBUG-UBIO-*] gate, set via UBIO_DEBUG_PERF=1
enum class HomeControllerMode { Ubcc, HaVi };
static HomeControllerMode g_homeControllerMode = HomeControllerMode::Ubcc;
static uint64_t g_haExactBase = 0;
static uint64_t g_haExactBytes = 64ULL * 1024 * 1024;
static size_t g_haMaxActive = 256;
static size_t g_haQueueDepth = 8;
static inline uint32_t gidOf(int node, int socket) {
    return static_cast<uint32_t>(node * g_numSockets + socket);
}

bool
sendCoh(Port *port, uint64_t tick, uint32_t srcModule, uint32_t dstModule,
        const CoherenceMessage &msg, bool toNetwork = false)
{
    const bool terminalAck = msg.h.type == CoherenceMessageType::ClearResp ||
        msg.h.type == CoherenceMessageType::WritebackResp ||
        (msg.h.type == CoherenceMessageType::HAPermissionResp && msg.b.haPermissionResp.status == HAStatus::Ok) ||
        msg.h.type == CoherenceMessageType::OuterFenceResp ||
        ((msg.h.type == CoherenceMessageType::HAPermissionAck ||
          msg.h.type == CoherenceMessageType::AtomicAck) && (msg.h.flags & CFLAG_ACCEPTED));
    if (terminalAck && !(msg.h.flags & CFLAG_ORDER_INJECT))
        for (auto i = g_orderInjections.begin(); i != g_orderInjections.end(); ++i) {
            if (!i->dropAck) continue;
            if (!matchesOrderInjection(*i, msg.h.order, msg.h.homeLinePa)) continue;
            const auto injection = *i;
            g_orderInjections.erase(i);
            LogInfo("UBIO", "[ORDER-INJECT] phase=TRIGGER action=ACK_LOSS session={} node={} cpu={} "
                "round={} argument={} type={} reqId={} tick={}", injection.session,
                injection.node, injection.cpu, injection.round, injection.argument,
                coherenceMsgTypeName(msg.h.type), msg.h.reqId, tick);
            return true;
        }
    static uint64_t droppedOrderAcks = 0;
    const char *drop = std::getenv("UBIO_ORDER_DROP_ACK_COUNT");
    if (terminalAck && !(msg.h.flags & CFLAG_ORDER_INJECT) && drop && *drop) {
        uint64_t limit = 0;
        panic_if(!parseUint64Field(drop, 10, limit), "invalid UBIO_ORDER_DROP_ACK_COUNT");
        if (droppedOrderAcks < limit) {
            ++droppedOrderAcks;
            LogWarn("UBIO", "[UBFAULT-TRIGGER] rule=order-ack-loss action=Drop type={} "
                "reqId={} src={} dst={} firedCount={} matchCount={} currentTick={}",
                coherenceMsgTypeName(msg.h.type), msg.h.reqId, msg.h.srcNode,
                msg.h.dstNode, droppedOrderAcks, limit, tick);
            return true; // transport accepted the packet; the actual wire copy is lost
        }
    }
    const bool traceReadPath =
        (msg.h.type == CoherenceMessageType::ReadReq) ||
        (msg.h.type == CoherenceMessageType::ReadResp);
    if (g_debugUbioPerf && (msg.h.type == CoherenceMessageType::ClearReq ||
        msg.h.type == CoherenceMessageType::ClearResp)) {
        LogDebug("UBIO",
                     "[DEBUG-UBIO-CLEAR] send type={} reqId={} pa=0x{:x} srcNode={} dstNode={} routeModule={} tick={}",
                     coherenceMsgTypeName(msg.h.type),
                     msg.h.reqId, msg.h.homeLinePa,
                     msg.h.srcNode, msg.h.dstNode,
                     dstModule,  tick);
    }
    if (!port) {
        if (g_debugUbioPerf && traceReadPath) {
            LogDebug("UBIO",
                         "[DEBUG-UBIO-RR-SEND] type={} sendCoh ret=false reason=no_port reqId={} srcNode={} dstNode={} dstModule={} tick={}",
                         coherenceMsgTypeName(msg.h.type),
                         msg.h.reqId, msg.h.srcNode, msg.h.dstNode,
                         dstModule,  tick);
        }
        return false;
    }
    Message *buf = AllocateSendMessage(port, tick);
    if (g_debugUbioPerf && traceReadPath) {
        LogDebug("UBIO",
                     "[DEBUG-UBIO-RR-SEND] type={} alloc ptr={} reqId={} srcNode={} dstNode={} dstModule={} tick={}",
                     coherenceMsgTypeName(msg.h.type),
                     static_cast<void*>(buf),
                     msg.h.reqId, msg.h.srcNode, msg.h.dstNode,
                     dstModule,  tick);
    }
    if (!buf) {
        if (g_debugUbioPerf && traceReadPath) {
            LogDebug("UBIO",
                         "[DEBUG-UBIO-RR-SEND] type={} sendCoh ret=false reason=sendAllocateBuffer_null reqId={} srcNode={} dstNode={} dstModule={} tick={}",
                         coherenceMsgTypeName(msg.h.type),
                         msg.h.reqId, msg.h.srcNode, msg.h.dstNode,
                         dstModule,  tick);
        }
        return false;
    }
    SetMessageSourceId(buf, srcModule);
    SetMessageTargetId(buf, dstModule);
    SetMessageRequestId(buf, msg.h.reqId);
    if (sizeof(msg) > GetMaxPayloadSize()) {
        if (g_debugUbioPerf && traceReadPath) {
            LogDebug("UBIO",
                         "[DEBUG-UBIO-RR-SEND] type={} sendCoh ret=false reason=payload_too_large reqId={} srcNode={} dstNode={} dstModule={} tick={}",
                         coherenceMsgTypeName(msg.h.type),
                         msg.h.reqId, msg.h.srcNode, msg.h.dstNode,
                         dstModule,  tick);
        }
        ReleaseMessage(buf);
        return false;
    }
    SetMessagePayload(buf, &msg, sizeof(msg));
    uint64_t sendTs = GetMessageTimestamp(buf);
    bool ok = SendMessage(port, buf);
    if (msg.h.type == CoherenceMessageType::UpgradeReq ||
        msg.h.type == CoherenceMessageType::UpgradeResp) {
        LogInfo("UBIO", "[UPGRADE-FORENSIC] stage={} routeSrcGid={} "
                "pa=0x{:x} type={} reqId={} epoch={} payloadSrc={}:{} "
                "dst={}:{} targetGid={} simTs={} sendOk={}",
                toNetwork ? "UBIO_NET_SEND" : "UBIO_GEM5_SEND",
                srcModule, msg.h.homeLinePa, coherenceMsgTypeName(msg.h.type),
                msg.h.reqId, msg.h.epoch, msg.h.srcNode, msg.h.srcSocket,
                msg.h.dstNode, msg.h.dstSocket, dstModule, sendTs, ok ? 1 : 0);
    }
    if (ok && TracePerfPolicy::get().shouldEmit("ubio")) {
        LogInfo("UBIO", "[TRACE-PERF] {}|{}|ubio|{}|0x{:x}|{}|{}",
                     sendTs, dstModule, msg.h.reqId, msg.h.homeLinePa,
                     toNetwork ? "SEND_NET" : "SEND_GEM5",
                     coherenceMsgTypeName(msg.h.type));
    }
    if (g_debugUbioPerf && traceReadPath) {
        LogDebug("UBIO",
                     "[DEBUG-UBIO-RR-SEND] type={} sendCoh ret={} reason={} reqId={} srcNode={} dstNode={} dstModule={} tick={}",
                     coherenceMsgTypeName(msg.h.type),
                     ok ? "true" : "false",
                     ok ? "ok" : "port_send_fail",
                     msg.h.reqId, msg.h.srcNode, msg.h.dstNode,
                     dstModule,  tick);
    }
    return ok;
}

bool
matchesNetEndpoint(const std::string &ep, int nid)
{
    return ep == ("ipc:///tmp/networksim_m" + std::to_string(nid) + "_p1");
}

    struct PendingBackstoreFill {
        uint64_t fireTick;
        uint64_t pa;
        bool found;
        UBCCController::BackstoreEntry entry;
    };

    struct PendingBackstoreAck {
        uint64_t fireTick;
        uint64_t pa;
        bool isDelete;
        bool existed;
        uint64_t snapshotEpoch;
    };

struct DsmDataStore {
    // Direct-indexed backing for the local 128 MiB home DSM segment. This is
    // home memory, not a PA-keyed cache or metadata shadow: the physical DSM
    // offset selects its fixed 64B location. A separate valid bit prevents a
    // zero-filled unwritten line from being mistaken for stored data.
    const uint64_t kSegmentBytes = cc::config::dsmSegmentBytes();
    static constexpr size_t kLineBytes = 64;
    const uint64_t kLineCount = kSegmentBytes / kLineBytes;
    cc::config::DsmBacking data{kSegmentBytes};
    std::vector<uint8_t> valid = std::vector<uint8_t>(kLineCount, 0);
    struct PendingDataOp {
        bool valid = false;
        uint64_t fireTick = 0;
        uint64_t pa = 0;
        bool isWrite = false;
        uint64_t byteMask = 0;
        uint64_t sequence = 0;
        std::array<uint8_t, 64> buf{};
        std::function<void(DsmDataStatus, const uint8_t*)> readCb;
        std::function<void(DsmDataStatus)> writeCb;
        std::function<bool()> writeGuard;
        std::function<void()> delayCb;
    };
    static constexpr size_t kMaxPendingDataOps = 256;
    uint64_t _dsmDramDelayPs = 50000;
    std::array<PendingDataOp, kMaxPendingDataOps> pending;
    size_t pendingCount = 0;
    size_t pendingHighwater = 0;
    uint64_t nextSequence = 1;
    uint64_t publicationDelays = 0;
    bool draining = false;

    uint64_t publicationFireTick(uint64_t tick, uint64_t pa, const cc::order::Stamp &order = {}) {
        for (auto i = g_orderInjections.begin(); i != g_orderInjections.end(); ++i) {
            if (!i->publication || !matchesOrderInjection(*i, order, pa)) continue;
            const auto injection = *i;
            g_orderInjections.erase(i);
            LogInfo("UBIO", "[ORDER-INJECT] phase=TRIGGER action=PUBLICATION_DELAY session={} node={} cpu={} "
                "round={} argument={} line=0x{:x} tick={} delay={}", injection.session,
                injection.node, injection.cpu, injection.round, injection.argument,
                pa, tick, injection.delay);
            return tick + _dsmDramDelayPs + injection.delay;
        }
        const char *delay = std::getenv("UBIO_ORDER_PUBLISH_DELAY_TICKS");
        if (!delay || !*delay) return tick + _dsmDramDelayPs;
        uint64_t extra = 0, count = 1;
        panic_if(!parseUint64Field(delay, 10, extra), "invalid UBIO_ORDER_PUBLISH_DELAY_TICKS");
        const char *limit = std::getenv("UBIO_ORDER_PUBLISH_DELAY_COUNT");
        panic_if(limit && *limit && !parseUint64Field(limit, 10, count),
                 "invalid UBIO_ORDER_PUBLISH_DELAY_COUNT");
        if (publicationDelays >= count) return tick + _dsmDramDelayPs;
        ++publicationDelays;
        panic_if(extra > UINT64_MAX - tick - _dsmDramDelayPs, "publication delay overflow");
        LogInfo("UBIO", "[ORDER-INJECT] phase=PUBLICATION_DELAY line=0x{:x} tick={} "
            "delay={} fired={} limit={}", pa, tick, extra, publicationDelays, count);
        return tick + _dsmDramDelayPs + extra;
    }

    bool enqueue(PendingDataOp op) {
        for (auto &slot : pending) {
            if (slot.valid)
                continue;
            op.valid = true;
            slot = std::move(op);
            ++pendingCount;
            pendingHighwater = std::max(pendingHighwater, pendingCount);
            return true;
        }
        return false;
    }

    void drain(uint64_t tick) {
        if (draining) return;
        draining = true;
        struct DrainGuard {
            bool &active;
            ~DrainGuard() { active = false; }
        } guard{draining};
        // Only work present at entry belongs to this dispatch. Callbacks may
        // append same-tick work, but cannot extend this drain indefinitely.
        const uint64_t sequenceLimit = nextSequence;
        for (size_t budget = pendingCount; budget; --budget) {
            PendingDataOp *ready = nullptr;
            for (auto &slot : pending) {
                if (!slot.valid || slot.sequence >= sequenceLimit || tick < slot.fireTick)
                    continue;
                bool earlierWrite = false;
                if (slot.isWrite) for (const auto &other : pending)
                    if (other.valid && other.isWrite && other.pa == slot.pa &&
                        other.sequence < slot.sequence) earlierWrite = true;
                if (earlierWrite) continue;
                if (!ready || slot.fireTick < ready->fireTick ||
                    (slot.fireTick == ready->fireTick &&
                     slot.sequence < ready->sequence))
                    ready = &slot;
            }
            if (!ready) break;
            PendingDataOp &slot = *ready;
            // Release finite queue credit before invoking protocol callbacks;
            // callbacks can enqueue successor work or reenter a drain path.
            PendingDataOp completed = std::move(slot);
            slot = PendingDataOp{};
            --pendingCount;
            if (completed.delayCb) {
                    completed.delayCb();
            } else if (completed.isWrite) {
                    if (completed.writeGuard && !completed.writeGuard()) {
                        if (completed.writeCb) completed.writeCb(DsmDataStatus::IoError);
                        continue;
                    }
                    const size_t line = (completed.pa & (kSegmentBytes - 1)) / kLineBytes;
                    uint8_t *dst = data.data() + line * kLineBytes;
                    for (size_t i = 0; i < kLineBytes; ++i)
                        if (completed.byteMask & (uint64_t{1} << i))
                            dst[i] = completed.buf[i];
                    valid[line] = 1;
                    if (completed.writeCb) completed.writeCb(DsmDataStatus::Ok);
            } else {
                    const size_t line = (completed.pa & (kSegmentBytes - 1)) / kLineBytes;
                    if (completed.readCb) {
                        const uint8_t zero64[64] = {};
                        completed.readCb(valid[line] ? DsmDataStatus::Ok
                                                 : DsmDataStatus::NotWritten,
                                     valid[line] ? data.data() + line * kLineBytes
                                                : zero64);
                    }
            }
        }
    }
    bool readData(uint64_t pa, uint64_t t,
                  std::function<void(DsmDataStatus, const uint8_t*)> cb) {
        PendingDataOp op;
        op.fireTick = t + _dsmDramDelayPs;
        op.pa = pa;
        op.sequence = nextSequence++;
        op.readCb = std::move(cb);
        return enqueue(std::move(op));
    }
    bool writeData(uint64_t pa, const uint8_t *buf, uint64_t) {
        const size_t line = (pa & (kSegmentBytes - 1)) / kLineBytes;
        std::memcpy(data.data() + line * kLineBytes, buf, kLineBytes);
        valid[line] = 1;
        return true;
    }
    // H64 async write: completion fires when data is in `data` map (visible to reads)
    bool writeDataAsync(uint64_t pa, const uint8_t *buf, uint64_t t,
                         std::function<void(DsmDataStatus)> cb,
                         const cc::order::Stamp &order = {}) {
        std::array<uint8_t, 64> a{};
        memcpy(a.data(), buf, 64);
        PendingDataOp op;
        op.fireTick = publicationFireTick(t, pa, order);
        op.pa = pa;
        op.isWrite = true;
        op.byteMask = ~uint64_t{0};
        op.sequence = nextSequence++;
        op.buf = a;
        op.writeCb = std::move(cb);
        if (enqueue(std::move(op)))
            return true;
        return false;
    }

    bool writeDataMaskedAsync(uint64_t pa, uint64_t byteMask, const uint8_t *buf,
                              uint64_t t,
                               std::function<void(DsmDataStatus)> cb,
                               std::function<bool()> guard = {},
                               const cc::order::Stamp &order = {}) {
        if (byteMask == ~uint64_t{0})
        {
            PendingDataOp op;
            op.fireTick = publicationFireTick(t, pa, order); op.pa = pa; op.isWrite = true;
            op.byteMask = byteMask; op.sequence = nextSequence++;
            std::memcpy(op.buf.data(), buf, 64); op.writeCb = std::move(cb);
            op.writeGuard = std::move(guard);
            return enqueue(std::move(op));
        }
        if (!byteMask)
            return false;
        PendingDataOp op;
        op.fireTick = publicationFireTick(t, pa, order);
        op.pa = pa;
        op.isWrite = true;
        op.byteMask = byteMask;
        op.sequence = nextSequence++;
        std::memcpy(op.buf.data(), buf, 64);
        op.writeCb = std::move(cb);
        op.writeGuard = std::move(guard);
        if (enqueue(std::move(op))) return true;
        return false;
    }

    bool delay(uint64_t t, std::function<void()> cb) {
        PendingDataOp op;
        op.fireTick = t + _dsmDramDelayPs;
        op.sequence = nextSequence++;
        op.delayCb = std::move(cb);
        return enqueue(std::move(op));
    }

    bool copyData(uint64_t pa, uint8_t *out) const {
        const size_t line = (pa & (kSegmentBytes - 1)) / kLineBytes;
        if (!valid[line]) return false;
        std::memcpy(out, data.data() + line * kLineBytes, kLineBytes);
        return true;
    }

    bool contains(uint64_t pa) const {
        const size_t line = (pa & (kSegmentBytes - 1)) / kLineBytes;
        return valid[line] != 0;
    }
};

// Phase 3: MetaRNFClient — async metadata page read/write via gem5 MetaRNFController
// Implements MetaRNFClientIF for BackstoreHostH64 integration.
struct MetaRNFClient : public MetaRNFClientIF {
    Port *_gem5Port = nullptr;
    uint64_t &_tickRef;
    int _nodeId = 0;
    int _socketId = 0;
    uint64_t _nextReqId = 0x8000000000000000ULL; // high bit set to avoid collision with normal reqIds

    struct PendingRead {
        uint64_t reqId;
        std::function<void(const uint8_t* data256)> callback;
    };
    std::map<uint64_t, PendingRead> _pendingReads;

    MetaRNFClient(uint64_t &tick) : _tickRef(tick) {}

    void init(Port *gem5Port, int nid, int sid) {
        _gem5Port = gem5Port;
        _nodeId = nid;
        _socketId = sid;
    }

    // Send MetaRNFReadReq to gem5; callback invoked when MetaRNFReadResp arrives
    void readPage(uint64_t pagePa, std::function<void(const uint8_t* data256)> callback) {
        uint64_t rid = _nextReqId++;
        CoherenceMessage req;
        req.h.type = CoherenceMessageType::MetaRNFReadReq;
        req.h.srcNode = _nodeId;
        req.h.srcSocket = _socketId;
        req.h.dstNode = _nodeId;
        req.h.dstSocket = _socketId;
        req.h.homeLinePa = pagePa;
        req.h.reqId = rid;
        req.b.metaRNF.pagePa = pagePa;
        _pendingReads[rid] = {rid, callback};
        const uint32_t gid = gidOf(_nodeId, _socketId);
        sendCoh(_gem5Port, _tickRef, gid, gid, req);
    }

    // Send MetaRNFWriteReq to gem5 (fire-and-forget)
    void writePage(uint64_t pagePa, const cc::glob::BackstorePage &page) {
        CoherenceMessage req;
        req.h.type = CoherenceMessageType::MetaRNFWriteReq;
        req.h.srcNode = _nodeId;
        req.h.srcSocket = _socketId;
        req.h.dstNode = _nodeId;
        req.h.dstSocket = _socketId;
        req.h.homeLinePa = pagePa;
        req.h.reqId = _nextReqId++;
        req.b.metaRNF.pagePa = pagePa;
        memcpy(req.b.metaRNF.data, &page, std::min(sizeof(page), (size_t)256));
        const uint32_t gid = gidOf(_nodeId, _socketId);
        sendCoh(_gem5Port, _tickRef, gid, gid, req);
    }

    // Phase D1: writePage variant that returns send success
    bool writePageD1(uint64_t pagePa, const cc::glob::BackstorePage &page) {
        CoherenceMessage req;
        req.h.type = CoherenceMessageType::MetaRNFWriteReq;
        req.h.srcNode = _nodeId;
        req.h.srcSocket = _socketId;
        req.h.dstNode = _nodeId;
        req.h.dstSocket = _socketId;
        req.h.homeLinePa = pagePa;
        req.h.reqId = _nextReqId++;
        req.b.metaRNF.pagePa = pagePa;
        memcpy(req.b.metaRNF.data, &page, std::min(sizeof(page), (size_t)256));
        const uint32_t gid = gidOf(_nodeId, _socketId);
        return sendCoh(_gem5Port, _tickRef, gid, gid, req);
    }

    // Phase D2: per-page write contexts for durable callback
    struct PendingWriteCtx {
        uint64_t reqId;
        uint64_t pagePa;
        std::function<void(bool)> callback;
    };
    std::map<uint64_t, PendingWriteCtx> _pendingWrites;
    uint64_t _nextWriteReqId = 0x9000000000000000ULL;

    bool writePageD2(uint64_t pagePa, const cc::glob::BackstorePage &page,
                     std::function<void(bool)> cb) {
        CoherenceMessage req;
        req.h.type = CoherenceMessageType::MetaRNFWriteReq;
        req.h.srcNode = _nodeId;
        req.h.srcSocket = _socketId;
        req.h.dstNode = _nodeId;
        req.h.dstSocket = _socketId;
        req.h.homeLinePa = pagePa;
        uint64_t rid = _nextWriteReqId++;
        req.h.reqId = rid;
        req.b.metaRNF.pagePa = pagePa;
        memcpy(req.b.metaRNF.data, &page, std::min(sizeof(page), (size_t)256));
        const uint32_t gid = gidOf(_nodeId, _socketId);
        bool sent = sendCoh(_gem5Port, _tickRef, gid, gid, req);
        if (sent) {
            _pendingWrites[rid] = {rid, pagePa, cb};
        } else if (cb) {
            cb(false);
        }
        return sent;
    }

    // ---- Phase 2+3: 64B line read with typed status ----
    // Req B: bucketOffset is logical flat-bucket index; UBAdapter maps to physical PA.
    static constexpr int kMaxLinePendingReads = 32;
    static constexpr int kMaxDeferredLineOps = 64;  // bounded deferred queue
    struct PendingLineRead {
        uint64_t reqId;
        uint64_t bucketOffset;
        std::function<void(MetaRNFLineStatus, const uint8_t* data64)> callback;
    };
    std::map<uint64_t, PendingLineRead> _pendingLineReads;
    uint64_t _nextLineReadReqId = 0xA000000000000000ULL;

    // Deferred-work mechanism: when called reentrantly from a response callback
    // (depth > 0), readLine/writeLine enqueue instead of calling sendCoh immediately.
    // The main loop drains deferred ops after each port message is processed.
    int _reentrantDepth = 0;
    struct DeferredLineOp {
        bool isWrite;
        uint64_t bucketOffset;
        uint8_t data[64];
        uint64_t reqId;
        std::function<void(MetaRNFLineStatus, const uint8_t* data64)> readCb;
        std::function<void(MetaRNFLineStatus)> writeCb;
    };
    DeferredLineOp _deferredOps[kMaxDeferredLineOps];
    int _deferredCount = 0;
    bool _deferredFull = false;  // set if a deferred op was dropped (Busy)
    bool _debugH64Pdes = false;  // [DEBUG-H64-PDES-*] gate

    void enterReentrant() { _reentrantDepth++; }
    void leaveReentrant() {
        if (_reentrantDepth > 0) _reentrantDepth--;
    }
    bool hasDeferred() const { return _deferredCount > 0; }

    int deferredLineCount(bool writes) const {
        int count = 0;
        for (int i = 0; i < _deferredCount; ++i)
            count += _deferredOps[i].isWrite == writes;
        return count;
    }

    void drainDeferred() {
        int drained = 0;
        while (_deferredCount > 0 && drained < kMaxDeferredLineOps) {
            int idx = -1;
            for (int i = 0; i < _deferredCount; ++i) {
                const bool hasCredit = _deferredOps[i].isWrite
                    ? _pendingLineWrites.size() < kMaxLinePendingWrites
                    : _pendingLineReads.size() < kMaxLinePendingReads;
                if (hasCredit) {
                    idx = i;
                    break;
                }
            }
            if (idx < 0)
                break;
            auto op = _deferredOps[idx];
            for (int i = idx + 1; i < _deferredCount; ++i)
                _deferredOps[i - 1] = _deferredOps[i];
            _deferredCount--;
            drained++;
            if (_debugH64Pdes) LogDebug("UBIO", "[DEBUG-H64-PDES-DRAIN-OP] n={} op={} off={} reqId=0x{:x} remain={}",
                         _nodeId, op.isWrite ? "WRITE" : "READ",
                         op.bucketOffset, op.reqId, _deferredCount);
            bool sent = false;
            if (op.isWrite) {
                _pendingLineWrites[op.reqId] = {op.reqId, op.bucketOffset, std::move(op.writeCb)};
                CoherenceMessage req;
                req.h.type = CoherenceMessageType::MetaRNFLineWriteReq;
                req.h.srcNode = _nodeId; req.h.srcSocket = _socketId;
                req.h.dstNode = _nodeId; req.h.dstSocket = _socketId;
                req.h.reqId = op.reqId;
                req.b.metaRNFLineWriteReq.bucketOffset = op.bucketOffset;
                memcpy(req.b.metaRNFLineWriteReq.data, op.data, 64);
                const uint32_t gid = gidOf(_nodeId, _socketId);
                sent = sendCoh(_gem5Port, _tickRef, gid, gid, req);
                if (!sent) {
                    if (_debugH64Pdes) LogDebug("UBIO", "[DEBUG-H64-PDES-DRAIN-FAIL] n={} write off={}",
                                 _nodeId, op.bucketOffset);
                    auto it = _pendingLineWrites.find(op.reqId);
                    if (it != _pendingLineWrites.end()) {
                        auto cb = std::move(it->second.callback);
                        _pendingLineWrites.erase(it);
                        if (cb) cb(MetaRNFLineStatus::IoError);
                    }
                }
            } else {
                _pendingLineReads[op.reqId] = {op.reqId, op.bucketOffset, std::move(op.readCb)};
                CoherenceMessage req;
                req.h.type = CoherenceMessageType::MetaRNFLineReadReq;
                req.h.srcNode = _nodeId; req.h.srcSocket = _socketId;
                req.h.dstNode = _nodeId; req.h.dstSocket = _socketId;
                req.h.reqId = op.reqId;
                req.b.metaRNFLineReadReq.bucketOffset = op.bucketOffset;
                const uint32_t gid = gidOf(_nodeId, _socketId);
                sent = sendCoh(_gem5Port, _tickRef, gid, gid, req);
                if (!sent) {
                    if (_debugH64Pdes) LogDebug("UBIO", "[DEBUG-H64-PDES-DRAIN-FAIL] n={} read off={}",
                                 _nodeId, op.bucketOffset);
                    auto it = _pendingLineReads.find(op.reqId);
                    if (it != _pendingLineReads.end()) {
                        auto cb = std::move(it->second.callback);
                        _pendingLineReads.erase(it);
                        if (cb) cb(MetaRNFLineStatus::IoError, nullptr);
                    }
                }
            }
        }
        _deferredFull = (_deferredCount >= kMaxDeferredLineOps);
    }

    void readLine(uint64_t bucketOffset,
                  std::function<void(MetaRNFLineStatus, const uint8_t* data64)> cb) {
        // Bounded: pending reads + deferred reads ≤ kMaxLinePendingReads (32)
        int combined = static_cast<int>(_pendingLineReads.size()) +
            deferredLineCount(false);
        if (combined >= kMaxLinePendingReads) {
            if (cb) cb(MetaRNFLineStatus::RetryableBusy, nullptr);
            return;
        }
        uint64_t rid = _nextLineReadReqId++;
        if (_reentrantDepth > 0) {
            // Defer: enqueue for later send, bounded by kMaxDeferredLineOps
            if (_deferredCount >= kMaxDeferredLineOps) {
                _deferredFull = true;
                if (cb) cb(MetaRNFLineStatus::RetryableBusy, nullptr);
                return;
            }
            if (_debugH64Pdes) LogDebug("UBIO", "[DEBUG-H64-PDES-DEFER] n={} read off={} depth={} cnt={}",
                         _nodeId, bucketOffset, _reentrantDepth, _deferredCount+1);
            auto& op = _deferredOps[_deferredCount++];
            op.isWrite = false; op.bucketOffset = bucketOffset;
            op.reqId = rid; op.readCb = std::move(cb);
            return;
        }
        // Non-reentrant: send immediately. On send failure, erase pending
        // and invoke callback with IoError — no leaked pending entry.
        _pendingLineReads[rid] = {rid, bucketOffset, std::move(cb)};
        CoherenceMessage req;
        req.h.type = CoherenceMessageType::MetaRNFLineReadReq;
        req.h.srcNode = _nodeId; req.h.srcSocket = _socketId;
        req.h.dstNode = _nodeId; req.h.dstSocket = _socketId;
        req.h.reqId = rid;
        req.b.metaRNFLineReadReq.bucketOffset = bucketOffset;
        const uint32_t gid = gidOf(_nodeId, _socketId);
        if (!sendCoh(_gem5Port, _tickRef, gid, gid, req)) {
            auto it = _pendingLineReads.find(rid);
            if (it != _pendingLineReads.end()) {
                auto cb2 = std::move(it->second.callback);
                _pendingLineReads.erase(it);
                if (cb2) cb2(MetaRNFLineStatus::IoError, nullptr);
            }
        }
    }

    bool retryReadLine(uint64_t bucketOffset,
                       std::function<void(MetaRNFLineStatus,
                                          const uint8_t* data64)> cb) override {
        // Outer-loop retries are older than deferred new work. Reserve the
        // next available in-flight read credit for them.
        if (_pendingLineReads.size() >= kMaxLinePendingReads) {
            if (cb) cb(MetaRNFLineStatus::RetryableBusy, nullptr);
            return false;
        }
        const uint64_t rid = _nextLineReadReqId++;
        _pendingLineReads[rid] = {rid, bucketOffset, std::move(cb)};
        CoherenceMessage req;
        req.h.type = CoherenceMessageType::MetaRNFLineReadReq;
        req.h.srcNode = _nodeId; req.h.srcSocket = _socketId;
        req.h.dstNode = _nodeId; req.h.dstSocket = _socketId;
        req.h.reqId = rid;
        req.b.metaRNFLineReadReq.bucketOffset = bucketOffset;
        const uint32_t gid = gidOf(_nodeId, _socketId);
        const bool sent = sendCoh(_gem5Port, _tickRef, gid, gid, req);
        if (!sent) {
            auto it = _pendingLineReads.find(rid);
            if (it != _pendingLineReads.end()) {
                auto cb2 = std::move(it->second.callback);
                _pendingLineReads.erase(it);
                if (cb2) cb2(MetaRNFLineStatus::IoError, nullptr);
            }
        }
        return sent;
    }

    void handleLineReadResp(const CoherenceMessage &msg) {
        uint64_t rid = msg.h.reqId;
        auto it = _pendingLineReads.find(rid);
        if (it == _pendingLineReads.end()) {
            if (_debugH64Pdes) LogDebug("UBIO", "[DEBUG-H64-PDES-RESP-DROP] n={} readResp reqId={} (not in pending)",
                         _nodeId, rid);
            return;
        }
        auto cb = std::move(it->second.callback);
        MetaRNFLineStatus st = msg.b.metaRNFLineReadResp.status;
        uint8_t data[64];
        memcpy(data, msg.b.metaRNFLineReadResp.data, 64);
        _pendingLineReads.erase(it);
        if (_debugH64Pdes) LogDebug("UBIO", "[DEBUG-H64-PDES-RESP-CB] n={} readResp reqId={} st={} depth={}",
                     _nodeId, rid, (int)st, _reentrantDepth);
        if (cb) cb(st, data);
    }

    // ---- Phase 2+3: 64B line write with typed status ----
    // Req B: bucketOffset is logical flat-bucket index; UBAdapter maps to physical PA.
    static constexpr int kMaxLinePendingWrites = 32;
    struct PendingLineWrite {
        uint64_t reqId;
        uint64_t bucketOffset;
        std::function<void(MetaRNFLineStatus)> callback;
    };
    std::map<uint64_t, PendingLineWrite> _pendingLineWrites;
    uint64_t _nextLineWriteReqId = 0xB000000000000000ULL;

    void writeLine(uint64_t bucketOffset, const uint8_t* data64,
                   std::function<void(MetaRNFLineStatus)> cb) {
        // Bounded: pending writes + deferred writes ≤ kMaxLinePendingWrites (32)
        int combined = static_cast<int>(_pendingLineWrites.size()) +
            deferredLineCount(true);
        if (combined >= kMaxLinePendingWrites) {
            if (cb) cb(MetaRNFLineStatus::RetryableBusy);
            return;
        }
        uint64_t rid = _nextLineWriteReqId++;
        if (_reentrantDepth > 0) {
            if (_deferredCount >= kMaxDeferredLineOps) {
                _deferredFull = true;
                if (cb) cb(MetaRNFLineStatus::RetryableBusy);
                return;
            }
            if (_debugH64Pdes) LogDebug("UBIO", "[DEBUG-H64-PDES-DEFER] n={} write off={} depth={} cnt={}",
                         _nodeId, bucketOffset, _reentrantDepth, _deferredCount+1);
            auto& op = _deferredOps[_deferredCount++];
            op.isWrite = true; op.bucketOffset = bucketOffset;
            op.reqId = rid; op.writeCb = std::move(cb);
            if (data64) memcpy(op.data, data64, 64);
            return;
        }
        _pendingLineWrites[rid] = {rid, bucketOffset, std::move(cb)};
        CoherenceMessage req;
        req.h.type = CoherenceMessageType::MetaRNFLineWriteReq;
        req.h.srcNode = _nodeId; req.h.srcSocket = _socketId;
        req.h.dstNode = _nodeId; req.h.dstSocket = _socketId;
        req.h.reqId = rid;
        req.b.metaRNFLineWriteReq.bucketOffset = bucketOffset;
        memcpy(req.b.metaRNFLineWriteReq.data, data64, 64);
        const uint32_t gid = gidOf(_nodeId, _socketId);
        if (!sendCoh(_gem5Port, _tickRef, gid, gid, req)) {
            auto it = _pendingLineWrites.find(rid);
            if (it != _pendingLineWrites.end()) {
                auto cb2 = std::move(it->second.callback);
                _pendingLineWrites.erase(it);
                if (cb2) cb2(MetaRNFLineStatus::IoError);
            }
        }
    }

    void handleLineWriteResp(const CoherenceMessage &msg) {
        uint64_t rid = msg.h.reqId;
        auto it = _pendingLineWrites.find(rid);
        if (it == _pendingLineWrites.end()) {
            if (_debugH64Pdes) LogDebug("UBIO", "[DEBUG-H64-PDES-WRESP-DROP] n={} writeResp reqId={} (not in pending)",
                         _nodeId, rid);
            return;
        }
        auto cb = std::move(it->second.callback);
        MetaRNFLineStatus st = msg.b.metaRNFLineWriteResp.status;
        _pendingLineWrites.erase(it);
        if (_debugH64Pdes) LogDebug("UBIO", "[DEBUG-H64-PDES-WRESP-CB] n={} writeResp reqId={} st={} depth={}",
                     _nodeId, rid, (int)st, _reentrantDepth);
        if (cb) cb(st);
    }

    // Handle MetaRNFWriteResp from gem5 (Phase D2)
    void handleWriteResp(const CoherenceMessage &msg) {
        uint64_t rid = msg.h.reqId;
        auto it = _pendingWrites.find(rid);
        if (it != _pendingWrites.end()) {
            bool durable = (msg.h.flags & 1) != 0;
            if (it->second.callback)
                it->second.callback(durable);
            _pendingWrites.erase(it);
        }
    }

    // Handle MetaRNFReadResp from gem5
    void handleResp(const CoherenceMessage &msg) {
        uint64_t rid = msg.h.reqId;
        auto it = _pendingReads.find(rid);
        if (it != _pendingReads.end()) {
            if (it->second.callback) {
                it->second.callback(msg.b.metaRNF.data);
            }
            _pendingReads.erase(it);
        } else {
            LogWarn("UBIO", "[MetaRNF] WARN: no pending read for reqId={}", rid);
        }
    }
};

struct UbioBackstoreHost : public UBCCHostIf, public UBCCOutboundIf {
    UBCCController &ubcc;
    Port *gem5Port;
    Port *netPort;
    int nodeId;
    int socketId;
    uint64_t &tickRef;
    // Legacy Schema A (Phase 3: retained only behind explicit opt-in)
    cc::glob::BackstoreSchemaA _schema;
    cc::glob::GroupIndex _groupIdx[cc::glob::BackstoreNumGroups];
    std::map<uint64_t, cc::glob::BackstorePage> _pages;
    uint64_t _nextPageId = 1;

    // Phase D5/D8: track locally-dirty pages
    std::set<uint64_t> _pagesDirty;
    std::map<uint64_t, std::vector<uint64_t>> _deferredReadsByPage;

    uint64_t _ubioDramDelayPs = 0;
    std::vector<PendingBackstoreFill> _pendingFills;
    std::vector<PendingBackstoreAck> _pendingBackstoreAcks;

    // Phase 3: H64 Host (production spill/fill path)
    bool _useH64;
    std::unique_ptr<cc::glob::BackstoreHostH64> _h64Host;

    DsmDataStore dsmData;
    using DataTxnKey = std::tuple<int, int, int, int, uint64_t, uint64_t,
                                  uint64_t, uint64_t, uint8_t, uint8_t>;
    std::set<DataTxnKey> pendingDataTxns;
    std::map<DataTxnKey, CoherenceMessage> pendingDataRequests;
    std::map<uint64_t, std::vector<CoherenceMessage>> pendingDataWrites;
    struct PendingDataResponse {
        DataTxnKey key;
        CoherenceMessage request;
        CoherenceMessage response;
    };
    std::deque<PendingDataResponse> pendingDataResponses;
    struct CompletedDataResponse {
        DataTxnKey key;
        CoherenceMessage request;
        CoherenceMessage response;
    };
    std::deque<CompletedDataResponse> completedDataResponses;
    cc::ru::AfterLedger ruAfterLedger;
    std::map<cc::ru::Identity,CoherenceMessage> ruAfterWaiters;
    static constexpr size_t kMaxPendingDataResponses = 512;

    static DataTxnKey dataTxnKey(const CoherenceMessage &request) {
        uint64_t semantics = 0;
        if (request.h.type == CoherenceMessageType::ReadReq) {
            semantics = request.b.readReq.neededPerm;
            if (request.h.flags & static_cast<uint32_t>(CFLAG_WRITE_INTENT))
                semantics |= uint64_t{1} << 8;
        } else if (request.h.type == CoherenceMessageType::WritebackReq) {
            semantics = request.b.writebackReq.byteMask;
        }
        return {static_cast<int>(request.h.type), request.h.srcNode,
                request.h.srcSocket, request.h.requesterNode,
                request.h.homeLinePa, request.h.epoch,
                request.h.reqId,
                semantics,
                request.h.type == CoherenceMessageType::WritebackReq
                    ? static_cast<uint8_t>(request.b.writebackReq.kind) : 0,
                request.h.type == CoherenceMessageType::WritebackReq
                    ? static_cast<uint8_t>(request.b.writebackReq.disposition) : 0};
    }

    static bool sameDataRequest(const CoherenceMessage &a,
                                const CoherenceMessage &b) {
        if (dataTxnKey(a) != dataTxnKey(b)) return false;
        if (a.h.type == CoherenceMessageType::ReadReq)
            return a.b.readReq.neededPerm == b.b.readReq.neededPerm &&
                a.b.readReq.parentReqId == b.b.readReq.parentReqId &&
                a.b.readReq.parentEpoch == b.b.readReq.parentEpoch &&
                a.b.readReq.phaseGeneration == b.b.readReq.phaseGeneration &&
                a.b.readReq.after == b.b.readReq.after &&
                cc::order::sameStamp(a.h.order,b.h.order) &&
                ((a.h.flags ^ b.h.flags) &
                 static_cast<uint32_t>(CFLAG_WRITE_INTENT)) == 0;
        if (a.h.type != CoherenceMessageType::WritebackReq) return true;
        return a.b.writebackReq.hasData == b.b.writebackReq.hasData &&
            a.b.writebackReq.parentInvalidateReqId == b.b.writebackReq.parentInvalidateReqId &&
            a.b.writebackReq.parentInvalidateEpoch == b.b.writebackReq.parentInvalidateEpoch &&
            a.b.writebackReq.predecessor == b.b.writebackReq.predecessor &&
            a.b.writebackReq.byteMask == b.b.writebackReq.byteMask &&
            std::memcmp(a.b.writebackReq.data, b.b.writebackReq.data, 64) == 0;
    }

    static bool sameDataEnvelope(const CoherenceMessage &a,
                                 const CoherenceMessage &b) {
        return a.h.type == b.h.type && a.h.srcNode == b.h.srcNode &&
            a.h.srcSocket == b.h.srcSocket &&
            a.h.requesterNode == b.h.requesterNode &&
            a.h.homeLinePa == b.h.homeLinePa && a.h.epoch == b.h.epoch &&
            a.h.reqId == b.h.reqId;
    }

    bool dataTxnPending(const CoherenceMessage &request) const {
        return pendingDataTxns.count(dataTxnKey(request)) != 0;
    }
    bool waitAfter(const CoherenceMessage &request) {
        const auto &after=request.b.readReq.after;
        const auto &h=request.h;
        cc::ru::Identity key{h.order.stream.session,h.homeLinePa,h.reqId,h.epoch,
                            h.requesterNode,h.srcSocket,h.homeNode,h.homeSocket};
        if (!after.reqId || ubcc.readAfterSatisfied(request)) return false;
        if (ruAfterLedger.done(request.h.srcNode,request.h.homeLinePa,after) && ubcc.satisfyReadAfter(request)) {
            ruAfterLedger.consume(request.h.srcNode,request.h.homeLinePa,after);
            // A retransmission can beat the queued wake notification. The
            // admitted request now owns the proof; do not strand its waiter
            // behind the receipt that was just consumed.
            ruAfterWaiters.erase(key);
            return false;
        }
        if (ruAfterWaiters.size()<64) ruAfterWaiters.emplace(key,request);
        return true;
    }
    void wakeAfter() {
        for(auto it=ruAfterWaiters.begin();it!=ruAfterWaiters.end();) {
            const auto &req=it->second;
            if (ubcc.readAfterSatisfied(req)) {
                it=ruAfterWaiters.erase(it);continue;
            }
            if(!ruAfterLedger.done(req.h.srcNode,req.h.homeLinePa,req.b.readReq.after)) {++it;continue;}
            CoherenceMessage response;
            response.h=req.h;response.h.type=CoherenceMessageType::ReadResp;
            response.h.srcNode=nodeId;response.h.srcSocket=socketId;
            response.h.dstNode=req.h.srcNode;response.h.dstSocket=req.h.srcSocket;response.h.flags=0;
            response.b.readResp=UBReadRespBody{};
            response.b.readResp.status=cc::ru::ReadStatus::RetryLater;
            response.b.readResp.recoveryVersion=cc::ru::WireVersion;
            if(!routeControlToTarget(response)) {++it;continue;}
            it=ruAfterWaiters.erase(it);
        }
    }

    bool dataWritePending(uint64_t pa) const {
        return pendingDataWrites.count(pa) != 0;
    }

    void completeDataResponse(const DataTxnKey &key,
                               const CoherenceMessage &request,
                               CoherenceMessage response) {
        response.h.order = request.h.order;
        // Persistence/data completion, not port admission, supplies Home proof.
        if (request.h.type == CoherenceMessageType::WritebackReq &&
            response.b.writebackResp.success) ubcc.completeOuterOrder(request);
        if (routeControlToTarget(response)) {
            completedDataResponses.push_back({key, request, response});
            pruneDataResponses();
            pendingDataTxns.erase(key);
            pendingDataRequests.erase(key);
            return;
        }
        panic_if(pendingDataResponses.size() >= kMaxPendingDataResponses,
                 "pending data response queue full reqId={}", response.h.reqId);
        pendingDataResponses.push_back({key, request, response});
    }

    void drainPendingDataResponses() {
        while (!pendingDataResponses.empty()) {
            PendingDataResponse &pending = pendingDataResponses.front();
            if (!routeControlToTarget(pending.response))
                return;
            completedDataResponses.push_back(
                {pending.key, pending.request, pending.response});
            pruneDataResponses();
            pendingDataTxns.erase(pending.key);
            pendingDataRequests.erase(pending.key);
            pendingDataResponses.pop_front();
        }
    }

    void pruneDataResponses() {
        for(auto i=completedDataResponses.begin();i!=completedDataResponses.end();)
            if(ubcc.outerOrderCompleted(i->request) ||
               (i->request.h.type==CoherenceMessageType::ReadReq && ubcc.readDataConsumed(i->request)))
                i=completedDataResponses.erase(i);
            else ++i;
        // Preserve existing bounded writeback-response policy; only live read
        // payloads must remain pinned until an actual matching Clear consumes them.
        while(completedDataResponses.size()>kMaxPendingDataResponses) {
            auto i=std::find_if(completedDataResponses.begin(),completedDataResponses.end(),
                [](const CompletedDataResponse &r) {return r.request.h.type!=CoherenceMessageType::ReadReq;});
            if(i==completedDataResponses.end()) break;
            completedDataResponses.erase(i);
        }
    }
    bool hasDataResponseCredit() {
        pruneDataResponses();
        return std::count_if(completedDataResponses.begin(),completedDataResponses.end(),
            [](const CompletedDataResponse &r) {return r.request.h.type==CoherenceMessageType::ReadReq;})
            +pendingDataRequests.size()<kMaxPendingDataResponses;
    }

    bool scheduleReadResponse(const CoherenceMessage &request,
                              CoherenceMessage response) {
        const DataTxnKey key = dataTxnKey(request);
        if (!pendingDataTxns.insert(key).second)
            return true;
        pendingDataRequests[key] = request;
        const bool queued = dsmData.readData(
            request.h.homeLinePa, tickRef,
            [this, key, request, response](DsmDataStatus status,
                                  const uint8_t *data) mutable {
                if (status == DsmDataStatus::RetryableBusy ||
                    status == DsmDataStatus::IoError) {
                    pendingDataTxns.erase(key);
                    return;
                }
                if ((status == DsmDataStatus::Ok ||
                     status == DsmDataStatus::NotWritten) && data) {
                    std::memcpy(response.b.readResp.grantData, data, 64);
                    response.h.flags |= static_cast<uint32_t>(CFLAG_HAS_DATA);
                }
                completeDataResponse(key, request, response);
            });
        if (!queued) {
            pendingDataTxns.erase(key);
            pendingDataRequests.erase(key);
        }
        return queued;
    }

    bool scheduleWritebackResponse(const CoherenceMessage &request,
                                   bool keepAsClean) {
        if (request.h.homeLinePa == 0x14030000 && framework::detail::LogDebugEnabled()) {
            framework::LogDebug("UBIO", "[WB-DIAG] stage=HOME_WRITE_REQ tick={} home={} socket={} pa=0x{:x} src={} sourceSocket={} requester={} epoch={} req={} kind={} disposition={} hasData={} mask=0x{:x} parent={} parentEpoch={} keepClean={}",
                tickRef, nodeId, socketId, request.h.homeLinePa, request.h.srcNode,
                request.h.srcSocket, request.h.requesterNode, request.h.epoch,
                request.h.reqId, static_cast<int>(request.b.writebackReq.kind),
                static_cast<int>(request.b.writebackReq.disposition),
                request.b.writebackReq.hasData, request.b.writebackReq.byteMask,
                request.b.writebackReq.parentInvalidateReqId,
                request.b.writebackReq.parentInvalidateEpoch, keepAsClean);
            if (request.b.writebackReq.hasData) {
                for (int i = 0; i < 64; i += 8) {
                    uint64_t word;
                    std::memcpy(&word, request.b.writebackReq.data + i, 8);
                    framework::LogDebug("UBIO", "[WB-DIAG] stage=HOME_PAYLOAD tick={} pa=0x{:x} src={} socket={} req={} offset={} word=0x{:x}",
                        tickRef, request.h.homeLinePa, request.h.srcNode,
                        request.h.srcSocket, request.h.reqId, i, word);
                }
            }
        }
        const DataTxnKey key = dataTxnKey(request);
        if (request.b.writebackReq.predecessor.reqId &&
            !ruAfterLedger.admit(request.h.srcNode,request.h.homeLinePa,request.b.writebackReq.predecessor))
            return false;
        if (!pendingDataTxns.insert(key).second) {
            auto pending = pendingDataWrites.find(request.h.homeLinePa);
            if (pending == pendingDataWrites.end()) return true;
            return std::any_of(pending->second.begin(), pending->second.end(),
                [&request](const CoherenceMessage &candidate) {
                    return sameDataRequest(candidate, request);
                });
        }
        pendingDataRequests[key] = request;
        const bool ownerWriteback = request.b.writebackReq.kind ==
            UBWritebackKind::OwnerWriteback;
        const int persistenceRequester = request.b.writebackReq.kind ==
            UBWritebackKind::InternalPublication ? -1 : request.h.requesterNode;
        const uint8_t disposition = static_cast<uint8_t>(
            request.b.writebackReq.disposition);
        if (!ubcc.reserveWritebackPersistence(
                request.h.homeLinePa, persistenceRequester,
                request.h.epoch, ownerWriteback, request.h.srcSocket,
                request.h.reqId, disposition,
                request.b.writebackReq.parentInvalidateReqId,
                request.b.writebackReq.parentInvalidateEpoch,
                request.b.writebackReq.parentInvalidateReqId ? request.h.srcNode : -1)) {
            if (request.h.homeLinePa == 0x14030000)
                framework::LogDebug("UBIO", "[WB-DIAG] stage=HOME_RESERVE_REJECT tick={} req={}", tickRef, request.h.reqId);
            pendingDataTxns.erase(key);
            pendingDataRequests.erase(key);
            return false;
        }
        pendingDataWrites[request.h.homeLinePa].push_back(request);
        if (request.h.homeLinePa == 0x14030000)
            framework::LogDebug("UBIO", "[WB-DIAG] stage=HOME_RESERVED tick={} req={} ownerWriteback={}", tickRef, request.h.reqId, ownerWriteback);
        const bool queued = dsmData.writeDataMaskedAsync(
            request.h.homeLinePa, request.b.writebackReq.byteMask,
            request.b.writebackReq.data, tickRef,
            [this, request, keepAsClean, ownerWriteback,
             disposition, persistenceRequester](DsmDataStatus status) {
            bool success = status == DsmDataStatus::Ok;
            if (request.h.homeLinePa == 0x14030000)
                framework::LogDebug("UBIO", "[WB-DIAG] stage=HOME_DATA_CALLBACK tick={} req={} status={} ownerWriteback={} keepClean={} recallMergeEligible={}", tickRef, request.h.reqId, static_cast<int>(status), ownerWriteback, keepAsClean, success && ownerWriteback && !keepAsClean);
            if (success && ownerWriteback && !keepAsClean &&
                ubcc.completeReservedOwnerWritebackRecall(
                    request.h.homeLinePa, persistenceRequester,
                    request.h.epoch, request.h.srcSocket, request.h.reqId,
                    request.b.writebackReq.data)) {
                // Matching recall and owner writeback share this one completed
                // persistence operation.
                if (request.h.homeLinePa == 0x14030000)
                    framework::LogDebug("UBIO", "[WB-DIAG] stage=HOME_RECALL_MERGED tick={} req={}", tickRef, request.h.reqId);
            } else {
                ubcc.releaseWritebackPersistence(
                    request.h.homeLinePa, persistenceRequester,
                    request.h.epoch, ownerWriteback, request.h.srcSocket,
                    request.h.reqId, disposition);
                if (success && ownerWriteback)
                    success = ubcc.processWriteback(
                        request.h.homeLinePa, request.h.requesterNode,
                        request.h.epoch, keepAsClean,
                        request.b.writebackReq.data);
            }
            auto pending = pendingDataWrites.find(request.h.homeLinePa);
            panic_if(pending == pendingDataWrites.end(),
                     "missing pending data write pa=0x{:x}", request.h.homeLinePa);
            auto &waiters = pending->second;
            auto waiterIt = std::find_if(waiters.begin(), waiters.end(),
                [&request](const CoherenceMessage &candidate) {
                    return dataTxnKey(candidate) == dataTxnKey(request);
                });
            panic_if(waiterIt == waiters.end(),
                     "missing pending data write tuple pa=0x{:x}", request.h.homeLinePa);
            CoherenceMessage waiter = *waiterIt;
            waiters.erase(waiterIt);
            if (waiters.empty()) pendingDataWrites.erase(pending);
            CoherenceMessage response;
            response.h.type = CoherenceMessageType::WritebackResp;
            response.h.srcNode = nodeId;
            response.h.srcSocket = socketId;
            response.h.dstNode = waiter.h.srcNode;
            response.h.dstSocket = waiter.h.srcSocket;
            response.h.homeLinePa = waiter.h.homeLinePa;
            response.h.epoch = waiter.h.epoch;
            response.h.reqId = waiter.h.reqId;
            response.b.writebackResp.success = success;
            if(success && request.b.writebackReq.predecessor.reqId) {
                panic_if(!ruAfterLedger.complete(request.h.srcNode,request.h.homeLinePa,
                    request.b.writebackReq.predecessor),"missing RU predecessor receipt");
                wakeAfter();
            }
            if (request.h.homeLinePa == 0x14030000)
                framework::LogDebug("UBIO", "[WB-DIAG] stage=HOME_WRITE_RESP tick={} req={} success={} flags={}", tickRef, request.h.reqId, success, response.h.flags);
            completeDataResponse(dataTxnKey(waiter), waiter, response);
        }, [this, request, ownerWriteback, disposition, persistenceRequester]() {
            return ubcc.validateWritebackPersistence(
                request.h.homeLinePa, persistenceRequester,
                request.h.epoch, ownerWriteback, request.h.srcSocket,
                request.h.reqId, disposition,
                request.b.writebackReq.parentInvalidateReqId,
                request.b.writebackReq.parentInvalidateEpoch,
                request.b.writebackReq.parentInvalidateReqId ? request.h.srcNode : -1);
        }, request.h.order);
        if (!queued) {
            ubcc.releaseWritebackPersistence(
                request.h.homeLinePa, persistenceRequester,
                request.h.epoch, ownerWriteback, request.h.srcSocket,
                request.h.reqId, disposition);
            auto pending = pendingDataWrites.find(request.h.homeLinePa);
            if (pending != pendingDataWrites.end()) {
                auto &waiters = pending->second;
                waiters.erase(std::remove_if(waiters.begin(), waiters.end(),
                    [&request](const CoherenceMessage &candidate) {
                        return dataTxnKey(candidate) == dataTxnKey(request);
                    }), waiters.end());
                if (waiters.empty()) pendingDataWrites.erase(pending);
            }
            pendingDataTxns.erase(key);
            pendingDataRequests.erase(key);
        }
        return queued;
    }
    // Exact H64 coverage becomes reportable only after every persisted group
    // has completed a validated scan. This is fixed group state, not a PA map.
    std::array<uint32_t, 256> h64GroupLive{};
    std::array<uint8_t, 256> h64GroupCovered{};
    bool h64CoverageScanInFlight = false;
    size_t h64CoverageCursor = 0;
    std::function<void()> pendingH64BloomScanRetry;
    MetaRNFClient _metaRNF;

    // Fixed admission table for push grants that need an authoritative home
    // read. This is not PA-keyed state: each entry owns one in-flight response
    // and is released by its typed completion.
    struct PendingGrantRead {
        bool active = false;
        bool readInFlight = false;
        bool dataReady = false;
        uint64_t retryTick = 0;
        uint8_t retryCount = 0;
        CoherenceMessage push{};

        void reset() {
            active = false;
            readInFlight = false;
            dataReady = false;
            retryTick = 0;
            retryCount = 0;
            // Inactive slots are never inspected. Reset the header and select
            // a fully initialized, callback-free union member without copying
            // indeterminate bytes from CoherenceMessageBody's empty ctor.
            push.h = CoherenceMessageHeader{};
            push.b.metaRNF = UBMetaRNFBody{};
        }
    };
    static constexpr size_t kMaxPendingGrantReads = 32;
    std::array<PendingGrantRead, kMaxPendingGrantReads> pendingGrantReads{};

    explicit UbioBackstoreHost(UBCCController &ctrl, Port *gport, Port *nport,
                               int nid, int sid, uint64_t &t,
                               bool useH64 = false,
                               const cc::glob::H64HostConfig *h64cfg = nullptr)
        : ubcc(ctrl), gem5Port(gport), netPort(nport),
          nodeId(nid), socketId(sid), tickRef(t),
          _useH64(useH64), _metaRNF(t)
    {
        _metaRNF.init(gport, nid, sid);

        if (_useH64 && h64cfg) {
            _h64Host.reset(new cc::glob::BackstoreHostH64(*h64cfg, &_metaRNF));
            LogInfo("UBIO", "[UBIO-H64-HOST] node={} socket={} "
                    "H64 host initialized: {} groups x {} buckets/group, "
                    "logical_lines={} table_start={}",
                    nid, sid,
                    h64cfg->num_groups, h64cfg->buckets_per_group,
                    h64cfg->metadata_socket_lines, h64cfg->tableDataStartOffset());
        }
    }

    cc::glob::BackstorePage* _getPage(uint64_t pagePa) {
        auto it = _pages.find(pagePa);
        return (it != _pages.end()) ? &it->second : nullptr;
    }

    bool routeControlToTarget(const CoherenceMessage &msg) {
        if (msg.h.dstNode == nodeId && msg.h.dstSocket == socketId) {
            // Use gidOf to compute the correct global module id for the target
            // adapter. Previously only nodeId (bare node number) was passed as
            // dstModule, which set the transport targetId to the wrong value. For
            // point-to-point ZMQ this is cosmetic, but the correct GID must be
            // in the header: the gem5 UBAdapter matches srcSocket<<dstSocket
            // and future topology-aware receivers may filter by targetId.
            uint32_t dstGid = gidOf(nodeId, socketId);
            const uint32_t srcGid = gidOf(nodeId, socketId);
            bool ok = sendCoh(gem5Port, tickRef, srcGid, dstGid, msg);
            if (g_debugUbioPerf) {
                LogDebug("UBIO",
                             "[DEBUG-CTRL-ROUTE] node={} sock={} local type={} reqId={} pa=0x{:x} ok={} tick={} dstGid={}",
                             nodeId, socketId, coherenceMsgTypeName(msg.h.type),
                             msg.h.reqId, msg.h.homeLinePa, ok ? 1 : 0, tickRef, dstGid);
            }
            return ok;
        }
        uint32_t dstGid = gidOf(msg.h.dstNode, msg.h.dstSocket);
        const uint32_t srcGid = gidOf(nodeId, socketId);
        bool ok = sendCoh(netPort, tickRef, srcGid, dstGid, msg, true);
        if (g_debugUbioPerf) {
            LogDebug("UBIO",
                         "[DEBUG-CTRL-ROUTE] node={} sock={} net type={} reqId={} pa=0x{:x} dst={}:{} dstGid={} ok={} tick={}",
                         nodeId, socketId, coherenceMsgTypeName(msg.h.type),
                         msg.h.reqId, msg.h.homeLinePa, msg.h.dstNode,
                         msg.h.dstSocket, dstGid, ok ? 1 : 0, tickRef);
        }
        return ok;
    }
    bool sendRecallReq(const CoherenceMessage &msg) override { return routeControlToTarget(msg); }
    bool sendInvalidateReq(const CoherenceMessage &msg) override { return routeControlToTarget(msg); }
    bool sendUpgradeAckNotify(const CoherenceMessage &msg) override { return routeControlToTarget(msg); }
    bool sendUpgradeResp(const CoherenceMessage &msg) override { return routeControlToTarget(msg); }
    bool queryLineMetaFromBackstore(const CoherenceMessage &request) {
        if (!_useH64 || !_h64Host) {
            return false;
        }
        _h64Host->lookup(
            request.h.homeLinePa,
            [this, request](const BackstoreCompletion &comp) {
                CoherenceMessage response;
                response.h.type = CoherenceMessageType::QueryLineMetaResp;
                response.h.srcNode = nodeId;
                response.h.srcSocket = socketId;
                response.h.dstNode = request.h.srcNode;
                response.h.dstSocket = request.h.srcSocket;
                response.h.homeLinePa = request.h.homeLinePa;
                response.h.reqId = request.h.reqId;
                const bool ok = comp.status == BackstoreStatus::Ok;
                response.b.queryLineMetaResp.found = ok && comp.found;
                response.b.queryLineMetaResp.epoch =
                    response.b.queryLineMetaResp.found ? comp.epoch : 0;
                if (response.b.queryLineMetaResp.found) {
                    UBCCDirEntry entry;
                    entry.state = comp.state;
                    entry.sharersMask = comp.sharersMask;
                    response.b.queryLineMetaResp.ownerNode =
                        UBCCDirEntry::ownerFromSharers(entry);
                } else {
                    response.b.queryLineMetaResp.ownerNode = -1;
                }
                LogInfo("UBIO",
                    "[QLM-H64-DONE] home={} pa=0x{:x} reqId={} status={} "
                    "found={} epoch={} owner={}",
                    nodeId, request.h.homeLinePa, request.h.reqId,
                    backstoreStatusName(comp.status),
                    response.b.queryLineMetaResp.found ? 1 : 0,
                    response.b.queryLineMetaResp.epoch,
                    response.b.queryLineMetaResp.ownerNode);
                routeControlToTarget(response);
            });
        return true;
    }
    bool sendGrantPush(const CoherenceMessage &msg) override {
        // Fence has its own bounded reliable state; never consume demand grant
        // slots or let grantTupleLive discard a rejected fence response.
        if (msg.h.type == CoherenceMessageType::OuterFenceResp)
            return routeControlToTarget(msg);
        CoherenceMessage push = msg;
        for (const PendingGrantRead &slot : pendingGrantReads) {
            if (slot.active && slot.push.h.type == push.h.type &&
                slot.push.h.homeLinePa == push.h.homeLinePa &&
                slot.push.h.requesterNode == push.h.requesterNode &&
                slot.push.h.dstSocket == push.h.dstSocket &&
                slot.push.h.reqId == push.h.reqId) {
                return true;
            }
        }
        if (push.h.type != CoherenceMessageType::ReadResp ||
            (push.h.flags & static_cast<uint32_t>(CFLAG_HAS_DATA))) {
            if (routeControlToTarget(push))
                return true;
            return reserveGrantSlot(push, true);
        }

        // Every grant without transaction-owned data resolves an asynchronous
        // authoritative home read, including written and first-touch lines.
        return reserveGrantSlot(push, false);
    }

    bool reserveGrantSlot(const CoherenceMessage &push, bool dataReady) {
        for (size_t i = 0; i < pendingGrantReads.size(); ++i) {
            PendingGrantRead &slot = pendingGrantReads[i];
            if (slot.active)
                continue;
            slot.active = true;
            slot.dataReady = dataReady;
            slot.retryTick = tickRef;
            slot.push = push;
            if (!dataReady)
                issuePendingGrantRead(i);
            return true;
        }
        return false;
    }

    void issuePendingGrantRead(size_t slotIdx) {
        PendingGrantRead &pending = pendingGrantReads[slotIdx];
        if (!pending.active || pending.readInFlight || pending.dataReady)
            return;
        pending.readInFlight = true;
        readDsmDataAsync(pending.push.h.homeLinePa,
            [this, slotIdx](DsmDataStatus status, const uint8_t *data) {
                PendingGrantRead &slot = pendingGrantReads[slotIdx];
                if (!slot.active)
                    return;
                slot.readInFlight = false;
                if (!ubcc.grantTupleLive(slot.push.h.homeLinePa,
                                         slot.push.h.requesterNode,
                                         slot.push.h.reqId)) {
                    slot.reset();
                    return;
                }
                if (status == DsmDataStatus::RetryableBusy) {
                    // The DSM fixed table is temporarily full. Keep this
                    // bounded response slot and retry after virtual time moves.
                    slot.retryTick = tickRef + dsmData._dsmDramDelayPs;
                    return;
                }
                panic_if(status == DsmDataStatus::NotWritten &&
                             ubcc.grantRequiresWrittenBacking(slot.push.h.homeLinePa),
                         "dirty recall absence without persisted backing pa=0x{:x}",
                         slot.push.h.homeLinePa);
                if ((status == DsmDataStatus::Ok ||
                     status == DsmDataStatus::NotWritten) && data) {
                    std::memcpy(slot.push.b.readResp.grantData, data, 64);
                    slot.push.h.flags |= static_cast<uint32_t>(CFLAG_HAS_DATA);
                } else {
                    slot.retryTick = tickRef + dsmData._dsmDramDelayPs;
                    if (slot.retryCount != UINT8_MAX)
                        ++slot.retryCount;
                    return;
                }
                slot.dataReady = true;
                trySendPendingGrant(slot);
            });
    }

    void trySendPendingGrant(PendingGrantRead &slot) {
        if (!slot.active || !slot.dataReady)
            return;
        if (slot.push.h.type == CoherenceMessageType::ReadResp &&
            !ubcc.grantTupleLive(slot.push.h.homeLinePa,
                                 slot.push.h.requesterNode,
                                 slot.push.h.reqId)) {
            slot.reset();
            return;
        }
        if (routeControlToTarget(slot.push)) {
            slot.reset();
            return;
        }
        slot.retryTick = tickRef + dsmData._dsmDramDelayPs;
        if (slot.retryCount != UINT8_MAX)
            ++slot.retryCount;
    }

    void advancePendingGrantReads(uint64_t tick) {
        for (size_t i = 0; i < pendingGrantReads.size(); ++i) {
            PendingGrantRead &slot = pendingGrantReads[i];
            if (!slot.active || slot.readInFlight || tick < slot.retryTick)
                continue;
            if (slot.dataReady)
                trySendPendingGrant(slot);
            else
                issuePendingGrantRead(i);
        }
    }
    uint64_t hostCurrentTick() const override { return tickRef; }

    void hostIssueBackstoreRead(uint64_t pa) override {
        // Phase 3: dispatch to H64 when active
        if (_useH64 && _h64Host) {
            _h64Host->lookup(pa, [this](const BackstoreCompletion &comp) {
                ubcc.onBackstoreH64Complete(comp);
            });
            return;
        }
        if (_useH64 && !_h64Host) {
            LogError("UBIO", "[BACKSTORE-READ-ERR] pa=0x{:x} H64 host not initialized", pa);
            _pendingFills.push_back({tickRef + 1, pa, false, UBCCController::BackstoreEntry{}});
            return;
        }

        // Legacy Schema A path below (unchanged)
        UBCCController::BackstoreEntry e{};
        bool found = false;
        int g = _schema.groupForPa(pa);
        std::vector<uint64_t> pages = _schema.candidatePagesForLookup(pa, _groupIdx[g]);
        LogInfo("UBIO", "[BACKSTORE-READ] pa=0x{:x} group={} candidates={} head=0x{:x} tail=0x{:x}",
                     pa, g, pages.size(), _groupIdx[g].page_directory[0],
                     _groupIdx[g].page_directory[1]);

        // Try local cache first (L1 cache role — keep _pages as write-through cache)
        for (auto pagePa : pages) {
            cc::glob::BackstorePage* p = _getPage(pagePa);
            if (!p) continue;
            cc::glob::BackstoreEntry schemaEntry;
            if (_schema.lookupInPage(pa, *p, schemaEntry) && !schemaEntry.deleted) {
                e.state = static_cast<MESIState>(schemaEntry.state);
                e.sharersMask = schemaEntry.sharersMask;
                e.epoch = schemaEntry.epoch;
                found = true;
                break;
            }
        }

        if (found || pages.empty()) {
            // Always defer completion at least one tick.  A synchronous fill
            // can replay a waiter before its caller has finished enqueueing
            // its writeback payload.
            _pendingFills.push_back({tickRef + std::max<uint64_t>(1, _ubioDramDelayPs),
                                      pa, found, e});
            LogInfo("UBIO", "[BACKSTORE-READ-DONE] pa=0x{:x} found={} local=1",
                         pa, found ? 1 : 0);
            return;
        }

        // Phase D8: if any candidate page is dirty (MetaRNF write in-flight),
        // defer this fill until the durable callback fires.
        for (auto pagePa : pages) {
            if (_pagesDirty.count(pagePa)) {
                LogInfo("UBIO",
                    "[BACKSTORE-READ-WAIT-DURABLE] pa=0x{:x} group={} page=0x{:x}",
                    pa, g, pagePa);
                _deferredReadsByPage[pagePa].push_back(pa);
                return;
            }
        }

        // Phase D13: chain-walk MetaRNF reads across all candidate pages.
        auto ctx = std::make_shared<ChainCtx>();
        ctx->idx = 0; ctx->maxSteps = (int)pages.size() + 4;

        // Store per-PA chain context so callback can access it
        _chainCtx[pa] = ctx;
        _chainPages[pa] = pages;
        _chainGroup[pa] = g;

        uint64_t firstPage = pages[0];
        LogInfo("UBIO", "[BACKSTORE-CHAIN-READ] pa=0x{:x} group={} page=0x{:x} idx=0/{}",
                     pa, g, firstPage, pages.size());
        ctx->idx = 1;

        _metaRNF.readPage(firstPage, [this, pa](const uint8_t* data256) {
            chainReadCallback(pa, data256);
        });
    }

    void hostScanH64BloomSlice(
        int slice, std::function<void(uint64_t)> onLive,
        std::function<void(bool)> completion) override {
        if (!_useH64 || !_h64Host || slice < 0 || slice >= ResidentDir::BloomGroups) {
            if (completion) completion(false);
            return;
        }
        struct SliceScan {
            int nextGroup = 0;
            int slice = 0;
            int groupRetries = 0;
            std::function<void(uint64_t)> onLive;
            std::function<void(bool)> completion;
        };
        auto scan = std::make_shared<SliceScan>();
        scan->slice = slice;
        scan->onLive = std::move(onLive);
        scan->completion = std::move(completion);
        auto issue = std::make_shared<std::function<void()>>();
        *issue = [this, scan, issue]() {
            while (scan->nextGroup < static_cast<int>(_h64Host->config().num_groups) &&
                   h64BloomSliceForGroup(scan->nextGroup) !=
                       static_cast<size_t>(scan->slice)) {
                ++scan->nextGroup;
            }
            if (scan->nextGroup >= static_cast<int>(_h64Host->config().num_groups)) {
                if (scan->completion) scan->completion(true);
                return;
            }
            const size_t group = static_cast<size_t>(scan->nextGroup++);
            auto liveCount = std::make_shared<uint32_t>(0);
            _h64Host->scanGroupLive(group,
                [scan, liveCount](const H64SlotEntry &entry) {
                    ++*liveCount;
                    if (scan->onLive) scan->onLive(entry.pa);
                },
                [this, scan, issue, group, liveCount](BackstoreStatus status) {
                    if (status != BackstoreStatus::Ok) {
                        if (++scan->groupRetries > 1024) {
                            if (scan->completion) scan->completion(false);
                            return;
                        }
                        scan->nextGroup = static_cast<int>(group);
                        panic_if(pendingH64BloomScanRetry,
                                 "multiple H64 Bloom group retries pending");
                        pendingH64BloomScanRetry = [issue]() { (*issue)(); };
                        return;
                    }
                    scan->groupRetries = 0;
                    recordH64CoverageGroup(group, *liveCount);
                    (*issue)();
                });
        };
        (*issue)();
    }

    void pumpH64BloomScanRetry() {
        if (!pendingH64BloomScanRetry)
            return;
        auto retry = std::move(pendingH64BloomScanRetry);
        pendingH64BloomScanRetry = nullptr;
        retry();
    }

    bool h64ExactCoverageKnown() const {
        if (!_useH64 || !_h64Host ||
            _h64Host->config().num_groups != h64GroupCovered.size())
            return false;
        for (uint8_t covered : h64GroupCovered) {
            if (!covered) return false;
        }
        return true;
    }

    uint64_t h64ExactLiveCount() const {
        if (!h64ExactCoverageKnown()) return 0;
        uint64_t count = 0;
        for (uint32_t groupCount : h64GroupLive) count += groupCount;
        return count;
    }

    void invalidateH64Coverage(uint64_t pa) {
        if (!_useH64 || !_h64Host) return;
        const size_t group = BackstoreSchemaH64::groupForPaStatic(
            pa, _h64Host->config().num_groups, _h64Host->config().hash_seed);
        if (group < h64GroupCovered.size())
            h64GroupCovered[group] = 0;
    }

    void applyH64CoverageMutation(const BackstoreCompletion &comp) {
        if (!_useH64 || !_h64Host || comp.status != BackstoreStatus::Ok)
            return;
        const size_t group = BackstoreSchemaH64::groupForPaStatic(
            comp.linePa, _h64Host->config().num_groups, _h64Host->config().hash_seed);
        if (group >= h64GroupCovered.size() || !h64GroupCovered[group])
            return;
        if (comp.op == BackstoreOp::Upsert && !comp.existed) {
            ++h64GroupLive[group];
        } else if (comp.op == BackstoreOp::Erase && comp.existed &&
                   h64GroupLive[group] > 0) {
            --h64GroupLive[group];
        }
    }

    void recordH64CoverageGroup(size_t group, uint32_t liveCount) {
        if (group < h64GroupLive.size()) {
            h64GroupLive[group] = liveCount;
            h64GroupCovered[group] = 1;
        }
    }

    void advanceH64Coverage() {
        if (!_useH64 || !_h64Host || h64CoverageScanInFlight ||
            !ubcc.allH64BloomSlicesValid() ||
            _h64Host->config().num_groups != h64GroupCovered.size() ||
            h64ExactCoverageKnown()) {
            return;
        }
        for (size_t n = 0; n < h64GroupCovered.size(); ++n) {
            const size_t group = (h64CoverageCursor + n) % h64GroupCovered.size();
            if (h64GroupCovered[group]) continue;
            h64CoverageCursor = (group + 1) % h64GroupCovered.size();
            h64CoverageScanInFlight = true;
            auto liveCount = std::make_shared<uint32_t>(0);
            _h64Host->scanGroupLive(group,
                [liveCount](const H64SlotEntry &) { ++*liveCount; },
                [this, group, liveCount](BackstoreStatus status) {
                    h64CoverageScanInFlight = false;
                    if (status == BackstoreStatus::Ok)
                        recordH64CoverageGroup(group, *liveCount);
                });
            return;
        }
    }

    // Phase D13: per-PA chain-walk state
    struct ChainCtx { size_t idx; int maxSteps; };
    std::map<uint64_t, std::shared_ptr<ChainCtx>> _chainCtx;
    std::map<uint64_t, std::vector<uint64_t>> _chainPages;
    std::map<uint64_t, int> _chainGroup;

    // Phase D8: replay reads deferred waiting for pagePa to become durable
    void replayDeferredReads(uint64_t pagePa) {
        auto it = _deferredReadsByPage.find(pagePa);
        if (it == _deferredReadsByPage.end()) return;
        auto pas = std::move(it->second);
        _deferredReadsByPage.erase(it);
        for (uint64_t pa : pas) {
            LogInfo("UBIO",
                "[BACKSTORE-READ-REPLAY-DURABLE] pa=0x{:x} page=0x{:x}",
                pa, pagePa);
            hostIssueBackstoreRead(pa);
        }
    }

    void chainReadCallback(uint64_t pa, const uint8_t* data256) {
        auto ctxIt = _chainCtx.find(pa);
        if (ctxIt == _chainCtx.end()) return;
        auto ctx = ctxIt->second;
        auto &pages = _chainPages[pa];
        int g = _chainGroup[pa];
        size_t curIdx = ctx->idx - 1; // the page we just read
        uint64_t pagePa = (curIdx < pages.size()) ? pages[curIdx] : 0;
        bool found2 = false;
        UBCCController::BackstoreEntry e2{};

        if (data256 && pagePa != 0) {
            cc::glob::BackstorePage pg;
            memcpy(&pg, data256, std::min(sizeof(pg), (size_t)256));
            auto localIt = _pages.find(pagePa);
            bool useLocal = (localIt != _pages.end());
            if (!useLocal && pg.hdr.page_id != 0) {
                _pages[pagePa] = pg; localIt = _pages.find(pagePa); useLocal = true;
            }
            cc::glob::BackstorePage* lp = useLocal ? &localIt->second : nullptr;
            cc::glob::BackstoreEntry schemaEntry;
            if (lp && _schema.lookupInPage(pa, *lp, schemaEntry) && !schemaEntry.deleted) {
                e2.state = static_cast<MESIState>(schemaEntry.state);
                e2.sharersMask = schemaEntry.sharersMask;
                e2.epoch = schemaEntry.epoch;
                found2 = true;
                LogInfo("UBIO", "[BACKSTORE-CHAIN-FOUND] pa=0x{:x} page=0x{:x}", pa, pagePa);
            }
            if (!found2 && lp && lp->hdr.next_page_ptr != 0) {
                bool already = false;
                for (auto p : pages) if (p == lp->hdr.next_page_ptr) { already = true; break; }
                if (!already) pages.push_back(lp->hdr.next_page_ptr);
            }
        }

        if (found2) {
            _chainCtx.erase(pa); _chainPages.erase(pa); _chainGroup.erase(pa);
            _pendingFills.push_back({tickRef + 1, pa, true, e2});
        } else if (ctx->idx < pages.size() && ctx->maxSteps > 0) {
            ctx->maxSteps--;
            uint64_t nextPage = pages[ctx->idx];
            LogInfo("UBIO", "[BACKSTORE-CHAIN-READ] pa=0x{:x} group={} page=0x{:x} idx={}/{}",
                         pa, g, nextPage, ctx->idx, pages.size());
            ctx->idx++;
            _metaRNF.readPage(nextPage, [this, pa](const uint8_t* d) { chainReadCallback(pa, d); });
        } else {
            LogInfo("UBIO", "[BACKSTORE-CHAIN-MISS] pa=0x{:x} group={} candidates={}", pa, g, pages.size());
            _chainCtx.erase(pa); _chainPages.erase(pa); _chainGroup.erase(pa);
            UBCCController::BackstoreEntry eMiss{};
            _pendingFills.push_back({tickRef + 1, pa, false, eMiss});
        }
    }

    void hostIssueBackstoreWrite(uint64_t pa) override {
        UBCCController::BackstoreEntry e{};
        if (!ubcc.snapshotResidentForBackstore(pa, e)) {
            LogInfo("UBIO", "[BACKSTORE-WRITE] pa=0x{:x} snapshot=0", pa);
            _pendingBackstoreAcks.push_back({tickRef + 1, pa, false, false, 0});
            return;
        }

        // Phase 3: dispatch to H64 when active
        if (_useH64 && _h64Host) {
            _h64Host->upsert(pa, e.state, e.sharersMask, e.epoch,
                [this](const BackstoreCompletion &comp) {
                    applyH64CoverageMutation(comp);
                    ubcc.onBackstoreH64Complete(comp);
                });
            return;
        }

        // Legacy Schema A path below
        ubcc.publishBloomLive(pa);
        int g = _schema.groupForPa(pa);
        cc::glob::BackstoreEntry schemaEntry;
        schemaEntry.pa = pa;
        schemaEntry.state = static_cast<cc::glob::UBCCMESIState>(e.state);
        schemaEntry.sharersMask = e.sharersMask;
        schemaEntry.epoch = e.epoch;
        schemaEntry.deleted = false;

        auto plan = _schema.planUpsert(pa, schemaEntry, _groupIdx[g]);
        if (plan.needs_new_page) plan.target_page_pa = _nextPageId++;
        LogInfo("UBIO", "[BACKSTORE-WRITE] pa=0x{:x} group={} page=0x{:x} new={} state={} sharers=0x{:x} epoch={}",
                     pa, g, plan.target_page_pa, plan.needs_new_page ? 1 : 0,
                     static_cast<int>(schemaEntry.state), schemaEntry.sharersMask, schemaEntry.epoch);
        cc::glob::BackstorePage* p = nullptr;
        if (plan.needs_new_page) {
            cc::glob::BackstorePage np; np.clear(); np.hdr.page_id = plan.target_page_pa;
            _pages[plan.target_page_pa] = np; p = &_pages[plan.target_page_pa];
        } else if (plan.needs_read_before) {
            p = _getPage(plan.target_page_pa);
        }
        if (!p) {
            LogError("UBIO", "[BACKSTORE-WRITE-FAIL] pa=0x{:x} page=0x{:x} reason=no_page", pa, plan.target_page_pa);
            _pendingBackstoreAcks.push_back({tickRef + 1, pa, false, false, e.epoch});
            return;
        }

        // D1 overflow allocation
        if (!plan.needs_new_page && p->isFull()) {
            uint64_t oldPagePa = plan.target_page_pa;
            uint64_t newPagePa = _nextPageId++;
            p->hdr.next_page_ptr = newPagePa;
            LogInfo("UBIO", "[BACKSTORE-OVERFLOW-ALLOC] pa=0x{:x} group={} oldPage=0x{:x} newPage=0x{:x} entries={}",
                         pa, g, oldPagePa, newPagePa, p->hdr.entry_count);
            _pagesDirty.insert(oldPagePa);
            _metaRNF.writePage(oldPagePa, *p);
            _pagesDirty.erase(oldPagePa);
            cc::glob::BackstorePage np; np.clear(); np.hdr.page_id = newPagePa;
            _pages[newPagePa] = np;
            cc::glob::BackstorePage* newP = &_pages[newPagePa];
            auto newPlan = plan;
            newPlan.needs_new_page = true; newPlan.target_page_pa = newPagePa; newPlan.needs_read_before = false;
            _schema.applyUpsert(*newP, pa, schemaEntry, newPlan);
            _schema.updateIndexAfterWrite(_groupIdx[g], newPlan, newPagePa);
            // D6: durable write of new overflow page via callback
            LogInfo("UBIO", "[BACKSTORE-WRITE-PENDING] pa=0x{:x} page=0x{:x}", pa, newPagePa);
            _pagesDirty.insert(newPagePa);
            uint64_t capPa = pa; uint64_t capPage = newPagePa;
            uint64_t capEpoch = e.epoch;
            _metaRNF.writePageD2(capPage, *newP,
                [this, capPa, capPage, capEpoch](bool durable) {
                if (durable) {
                    LogInfo("UBIO", "[BACKSTORE-WRITE-DURABLE] pa=0x{:x} page=0x{:x}", capPa, capPage);
                    _pagesDirty.erase(capPage);
                    replayDeferredReads(capPage);
                    _pendingBackstoreAcks.push_back(
                        {tickRef + 1, capPa, false, true, capEpoch});
                } else {
                    LogError("UBIO", "[BACKSTORE-WRITE-FAIL] pa=0x{:x} page=0x{:x} reason=remote", capPa, capPage);
                }
            });
            return;
        }

        _schema.applyUpsert(*p, pa, schemaEntry, plan);
        _schema.updateIndexAfterWrite(_groupIdx[g], plan, plan.target_page_pa);
        // D6: durable write via callback
        LogInfo("UBIO", "[BACKSTORE-WRITE-PENDING] pa=0x{:x} page=0x{:x}", pa, plan.target_page_pa);
        _pagesDirty.insert(plan.target_page_pa);
        uint64_t capPa2 = pa; uint64_t capPage2 = plan.target_page_pa;
        uint64_t capEpoch2 = e.epoch;
        _metaRNF.writePageD2(capPage2, *p,
            [this, capPa2, capPage2, capEpoch2](bool durable) {
            if (durable) {
                LogInfo("UBIO", "[BACKSTORE-WRITE-DURABLE] pa=0x{:x} page=0x{:x}", capPa2, capPage2);
                _pagesDirty.erase(capPage2);
                replayDeferredReads(capPage2);
                _pendingBackstoreAcks.push_back(
                    {tickRef + 1, capPa2, false, true, capEpoch2});
            } else {
                LogError("UBIO", "[BACKSTORE-WRITE-FAIL] pa=0x{:x} page=0x{:x} reason=remote", capPa2, capPage2);
            }
        });
    }


    void hostIssueBackstoreDelete(uint64_t pa) override {
        const uint64_t deleteEpoch = ubcc.getEpochForLine(pa);
        // Phase 3: dispatch to H64 when active
        if (_useH64 && _h64Host) {
            _h64Host->erase(pa, deleteEpoch,
                [this](const BackstoreCompletion &comp) {
                    applyH64CoverageMutation(comp);
                    ubcc.onBackstoreH64Complete(comp);
                });
            return;
        }

        // Legacy Schema A path below
        int g = _schema.groupForPa(pa);
        auto plan = _schema.planDelete(pa, _groupIdx[g]);
        cc::glob::BackstorePage* p = _getPage(plan.target_page_pa);
        bool existed = p && _schema.applyDelete(*p, pa, plan);
        ubcc.directory().bloomRemove(pa);
        // Phase 3: Write-through modified page back to MetaRNF
        if (existed && p) {
            _metaRNF.writePage(plan.target_page_pa, *p);
        }
        _pendingBackstoreAcks.push_back(
            {tickRef + 1, pa, true, existed, deleteEpoch});
    }

    void readDsmData(uint64_t pa, std::function<void(const uint8_t*)> cb) override {
        readDsmDataAsync(pa, [cb = std::move(cb)](DsmDataStatus, const uint8_t *data) {
            if (cb) cb(data);
        });
    }
    void readDsmDataAsync(uint64_t pa,
                          std::function<void(DsmDataStatus, const uint8_t*)> completion) override {
        auto failCompletion = completion;
        if (!dsmData.readData(pa, tickRef, std::move(completion)) && failCompletion)
            failCompletion(DsmDataStatus::RetryableBusy, nullptr);
    }
    void writeDsmData(uint64_t pa, const uint8_t *buf) override { dsmData.writeData(pa, buf, tickRef); }
    void writeDsmDataAsync(uint64_t pa, const uint8_t *buf,
                           std::function<void(bool)> completion) override {
        writeDsmDataAsyncStatus(pa, buf,
            [completion = std::move(completion)](DsmDataStatus status) {
                if (completion) completion(status == DsmDataStatus::Ok);
            });
    }
    void writeDsmDataAsyncStatus(uint64_t pa, const uint8_t *buf,
                                  std::function<void(DsmDataStatus)> completion) override {
        auto failCompletion = completion;
        if (!dsmData.writeDataAsync(pa, buf, tickRef, std::move(completion)) &&
            failCompletion)
            failCompletion(DsmDataStatus::RetryableBusy);
    }

    // Drain expired pending backstore fills (T_ubio_dram expiry).
    // Must be called from the main loop every tick after clock advances,
    // so delayed fills fire at the correct simulated time.
    void drainPendingFills(uint64_t tick) {
        if (_pendingFills.empty()) return;
        auto it = _pendingFills.begin();
        while (it != _pendingFills.end()) {
            if (tick >= it->fireTick) {
                ubcc.onBackstoreFillComplete(it->pa, it->found, it->entry);
                it = _pendingFills.erase(it);
            } else {
                ++it;
            }
        }
    }

    void drainPendingBackstoreAcks(uint64_t tick) {
        auto it = _pendingBackstoreAcks.begin();
        while (it != _pendingBackstoreAcks.end()) {
            if (tick >= it->fireTick) {
                if (it->isDelete)
                    ubcc.onBackstoreDeleteAck(
                        it->pa, it->existed, it->snapshotEpoch);
                else {
                    ubcc.onBackstoreWriteAck(it->pa, it->snapshotEpoch);
                    // Phase D5: clear dirty flags for pages that may
                    // have been pending when this PA was written.
                    // We don't know exact pagePa, but the ack means
                    // the write is durable; any reads will now see
                    // the MetaRNF data.
                }
                it = _pendingBackstoreAcks.erase(it);
            } else {
                ++it;
            }
        }
    }

};

// Wire/transport adapter for the VI home controller.  The HA core deliberately
// knows neither CoherenceMessage nor Port; this class owns those translations
// and the DsmDataStore persistence completions.
struct HomeVIHost {
    Port *gem5Port;
    Port *netPort;
    int nodeId;
    int socketId;
    uint64_t &tickRef;
    DsmDataStore dsmData;

    HomeVIHost(Port *gem5, Port *net, int nid, int sid, uint64_t &tick)
        : gem5Port(gem5), netPort(net), nodeId(nid), socketId(sid), tickRef(tick)
    {}

    bool routeControlToTarget(const CoherenceMessage &msg) {
        if (msg.h.dstNode == nodeId && msg.h.dstSocket == socketId)
            return sendCoh(gem5Port, tickRef,
                           gidOf(nodeId, socketId),
                           gidOf(nodeId, socketId), msg);
        return sendCoh(netPort, tickRef,
                       gidOf(nodeId, socketId),
                       gidOf(msg.h.dstNode, msg.h.dstSocket), msg, true);
    }
};

struct HomeVIAdapter {
    cc::ha::HAController &ha;
    HomeVIHost &host;
    int nodeId;
    int socketId;
    uint64_t &tickRef;
    size_t maxActive;
    NodeAddressMap addressMap;

    struct RequestContext {
        uint16_t requesterNode = 0;
        uint16_t requesterSocket = 0;
        uint64_t address = 0;
        uint64_t wireReqId = 0;
        HAOperation operation = HAOperation::Read;
        uint64_t epoch = 0;
        uint64_t byteMask = 0;
        bool fullLineValid = false;
        std::array<uint8_t, 64> data{};
        bool hasData = false;
        bool atomic = false;
        CoherenceMessage atomicWire;
        CoherenceMessage orderWire;
    };
    struct WireRequestKey {
        uint16_t node = 0;
        uint16_t socket = 0;
        uint64_t address = 0;
        uint64_t reqId = 0;
        HAOperation operation = HAOperation::Read;
        uint64_t epoch = 0;
        bool operator<(const WireRequestKey &o) const {
            return std::tie(node, socket, address, reqId, operation, epoch) <
                   std::tie(o.node, o.socket, o.address, o.reqId, o.operation, o.epoch);
        }
    };
    struct ResponseKey {
        CoherenceMessageType type = CoherenceMessageType::ReadReq;
        uint16_t node = 0;
        uint16_t socket = 0;
        uint64_t address = 0;
        uint64_t reqId = 0;
        bool operator<(const ResponseKey &o) const {
            return std::tie(type, node, socket, address, reqId) <
                   std::tie(o.type, o.node, o.socket, o.address, o.reqId);
        }
    };
    struct WritebackContext {
        uint16_t node = 0;
        uint16_t socket = 0;
        uint64_t address = 0;
        uint64_t wireReqId = 0;
        CoherenceMessage request;
    };
    std::map<uint64_t, RequestContext> requests;
    std::map<WireRequestKey, uint64_t> wireRequests;
    std::map<ResponseKey, uint64_t> expectedResponses;
    std::map<uint64_t, WritebackContext> writebacks;
    struct CompletedPermission {
        WireRequestKey key;
        uint64_t byteMask = 0;
        bool fullLineValid = false;
        std::array<uint8_t, 64> requestData{};
        bool hasData = false;
        CoherenceMessage response;
    };
    static constexpr size_t kMaxCompletedPermissions = 256;
    std::deque<CompletedPermission> completedPermissions;
    // TEST-ONLY receipts, minted only after real HA InstallAck acceptance.
    std::map<std::tuple<uint64_t, uint16_t, uint16_t, uint64_t>, CoherenceMessage> completedHAClears;
    std::deque<std::tuple<uint64_t, uint16_t, uint16_t, uint64_t>> completedHAClearFifo;
    struct PendingHAOutput {
        CoherenceMessage message;
        uint64_t internalId = 0;
        bool retireReject = false;
        bool permissionResponse = false;
        uint64_t retireWriteback = 0;
    };
    static constexpr size_t kMaxPendingHAOutputs = 512;
    std::deque<PendingHAOutput> pendingHAOutputs;
    struct CompletedHAWriteback {
        CoherenceMessage request;
        CoherenceMessage response;
    };
    static constexpr size_t kMaxCompletedHAWritebacks = 256;
    std::deque<CompletedHAWriteback> completedHAWritebacks;
    std::set<std::pair<uint64_t, uint64_t>> pendingDsmRetries;
    struct PendingTokenRevoke { CoherenceMessage message; uint64_t parent=0, retry=0; };
    std::map<uint64_t,PendingTokenRevoke> pendingTokenRevokes;
    std::set<uint64_t> atomicPublishBusyInjected;
    uint64_t nextInternalReqId = 1;
    uint64_t nextControlSeq = 1;

    void snapshotPending(cc::snapshot::Writer &h) const {
        using cc::snapshot::field;
        auto wire=[&](const CoherenceMessage &m){h.row("{\"owner\":\"HomeVIAdapter\",\"phase\":\"pending\","+field("pa",m.h.homeLinePa)+","+field("reqId",m.h.reqId)+","+field("home",m.h.homeNode)+","+field("requester",m.h.requesterNode)+","+field("kind",unsigned(m.h.type))+"}");};
        h.collection("requests",requests,256,[&](const auto &x){wire(x.second.orderWire);});
        h.collection("writebacks",writebacks,256,[&](const auto &x){wire(x.second.request);});
        h.collection("pendingHAOutputs",pendingHAOutputs,512,[&](const auto &x){wire(x.message);});
        h.collection("pendingTokenRevokes",pendingTokenRevokes,256,[&](const auto &x){wire(x.second.message);});
        h.collection("pendingDsmRetries",pendingDsmRetries,256,[&](const auto &x){h.row("{"+field("pa",x.first)+","+field("reqId",x.second)+",\"unavailable_reason\":\"retry stores PA/internal id only\"}");});
        h.collection("expectedResponses",expectedResponses,512,[&](const auto &x){h.row("{"+field("pa",x.first.address)+","+field("reqId",x.first.reqId)+","+field("node",x.first.node)+","+field("type",unsigned(x.first.type))+"}");});
        h.collection("wireRequests",wireRequests,512,[&](const auto &x){h.row("{"+field("pa",x.first.address)+","+field("reqId",x.first.reqId)+","+field("node",x.first.node)+","+field("epoch",x.first.epoch)+"}");});
    }

    HomeVIAdapter(cc::ha::HAController &controller, HomeVIHost &backing,
                  int nid, int sid, uint64_t &tick, size_t activeLimit)
        : ha(controller), host(backing), nodeId(nid), socketId(sid),
          tickRef(tick), maxActive(activeLimit),
          addressMap(g_numNodes, g_numSockets)
    {}

    uint32_t participant(uint32_t node, uint32_t socket) const {
        (void)socket; // Endpoint routing context is not a directory holder.
        return node;
    }

    uint32_t participantNode(uint32_t plane) const {
        return plane;
    }

    uint16_t participantSocket(uint32_t plane) const {
        (void)plane;
        return static_cast<uint16_t>(socketId); // Address-selected node HN.
    }

    std::string traceSharers(uint64_t address) const {
        // Overflow presence is reconstructed in transient controller state, not
        // stored in the exact directory. Do not invent a zero bitmap or index
        // outside that directory merely to evaluate a TRACE argument.
        if (!ha.directory().contains(address)) return "overflow/unknown";
        std::ostringstream text;
        text << "0x" << std::hex << ha.directory().sharers(address);
        return text.str();
    }

    uint64_t allocInternalReqId() {
        while (!nextInternalReqId || requests.count(nextInternalReqId) ||
               writebacks.count(nextInternalReqId))
            ++nextInternalReqId;
        return nextInternalReqId++;
    }

    bool samePermissionPayload(const RequestContext &context,
                               const CoherenceMessage &msg) const {
        // Recall/memory completion replaces context.data with the resolved line.
        // A retransmission must match the immutable uploaded request, not that
        // evolving response buffer (including for a read that fetched data).
        const auto &original = context.orderWire.b.haPermissionReq;
        const auto &retry = msg.b.haPermissionReq;
        return original.operation == retry.operation &&
            original.byteMask == retry.byteMask &&
            std::memcmp(original.reserved, retry.reserved, sizeof(original.reserved)) == 0 &&
            std::memcmp(original.data, retry.data, sizeof(original.data)) == 0;
    }

    void rememberPermission(const RequestContext &context,
                             const CoherenceMessage &response) {
        if (response.b.haPermissionResp.status == HAStatus::Ok)
            ha.rememberOuterResponse(context.orderWire, response);
        CompletedPermission done;
        done.key = {context.requesterNode, context.requesterSocket,
                    context.address, context.wireReqId,
                    context.operation, context.epoch};
        done.byteMask = context.byteMask;
        done.fullLineValid = context.fullLineValid;
        std::memcpy(done.requestData.data(), context.orderWire.b.haPermissionReq.data, 64);
        done.hasData = context.operation == HAOperation::Write;
        done.response = response;
        completedPermissions.push_back(std::move(done));
        if (completedPermissions.size() > kMaxCompletedPermissions)
            completedPermissions.pop_front();
    }

    bool queueHAOutput(const CoherenceMessage &message, uint64_t internalId,
                       bool retireReject, bool permissionResponse = false,
                       uint64_t retireWriteback = 0) {
        for (const auto &pending : pendingHAOutputs) {
            if (pending.message.h.type == message.h.type &&
                pending.message.h.dstNode == message.h.dstNode &&
                pending.message.h.dstSocket == message.h.dstSocket &&
                pending.message.h.homeLinePa == message.h.homeLinePa &&
                pending.message.h.reqId == message.h.reqId)
                return true;
        }
        if (pendingHAOutputs.size() >= kMaxPendingHAOutputs) return false;
        pendingHAOutputs.push_back(
            {message, internalId, retireReject, permissionResponse,
             retireWriteback});
        return true;
    }

    void retryHAOutputs() {
        for(auto &item:pendingTokenRevokes) {
            auto &p=item.second;
            if(tickRef>=p.retry && host.routeControlToTarget(p.message)) p.retry=tickRef+1000000;
        }
        while (!pendingHAOutputs.empty()) {
            const PendingHAOutput pending = pendingHAOutputs.front();
            if (!host.routeControlToTarget(pending.message)) return;
            pendingHAOutputs.pop_front();
            auto context = requests.find(pending.internalId);
            if (pending.permissionResponse && context != requests.end())
                rememberPermission(context->second, pending.message);
            if (pending.retireReject && pending.internalId)
                eraseRequest(pending.internalId);
            if (pending.retireWriteback) {
                auto wb = writebacks.find(pending.retireWriteback);
                if (wb != writebacks.end()) {
                    completedHAWritebacks.push_back(
                        {wb->second.request, pending.message});
                    if (completedHAWritebacks.size() > kMaxCompletedHAWritebacks)
                        completedHAWritebacks.pop_front();
                    writebacks.erase(wb);
                }
            }
        }
    }

    bool sendReliable(CoherenceMessage message, uint64_t internalId = 0,
                      bool retireReject = false,
                      bool permissionResponse = false,
                        uint64_t retireWriteback = 0) {
        if (retireWriteback) {
            auto wb = writebacks.find(retireWriteback);
            if (wb != writebacks.end()) message.h.order = wb->second.request.h.order;
        }
        if (retireWriteback && message.b.writebackResp.success) {
            auto wb = writebacks.find(retireWriteback);
            if (wb != writebacks.end()) ha.rememberOuterResponse(wb->second.request, message);
        }
        if (host.routeControlToTarget(message)) {
            if (retireWriteback) {
                auto wb = writebacks.find(retireWriteback);
                if (wb != writebacks.end()) {
                    completedHAWritebacks.push_back({wb->second.request, message});
                    if (completedHAWritebacks.size() > kMaxCompletedHAWritebacks)
                        completedHAWritebacks.pop_front();
                    writebacks.erase(wb);
                }
            }
            return true;
        }
        return queueHAOutput(message, internalId, retireReject,
                             permissionResponse, retireWriteback);
    }

    ResponseKey responseKey(CoherenceMessageType type,
                            const CoherenceMessage &msg) const {
        return {type, msg.h.srcNode, msg.h.srcSocket,
                msg.h.homeLinePa, msg.h.reqId};
    }

    bool takeExpected(CoherenceMessageType type, const CoherenceMessage &msg,
                      uint64_t &internalId) {
        auto it = expectedResponses.find(responseKey(type, msg));
        if (it == expectedResponses.end()) return false;
        internalId = it->second;
        expectedResponses.erase(it);
        return true;
    }

    void eraseRequest(uint64_t internalId) {
        auto it = requests.find(internalId);
        if (it == requests.end()) return;
        wireRequests.erase({it->second.requesterNode, it->second.requesterSocket,
                            it->second.address, it->second.wireReqId,
                            it->second.operation, it->second.epoch});
        for (auto expected = expectedResponses.begin();
             expected != expectedResponses.end();) {
            if (expected->second == internalId) expected = expectedResponses.erase(expected);
            else ++expected;
        }
        requests.erase(it);
    }

    void sendPermissionStatus(const CoherenceMessage &request, HAStatus status) {
        CoherenceMessage response;
        response.h.order = request.h.order;
        response.h.type = CoherenceMessageType::HAPermissionResp;
        response.h.srcNode = nodeId;
        response.h.srcSocket = socketId;
        response.h.dstNode = request.h.srcNode;
        response.h.dstSocket = request.h.srcSocket;
        response.h.homeNode = nodeId;
        response.h.homeSocket = socketId;
        response.h.homeLinePa = request.h.homeLinePa;
        response.h.reqId = request.h.reqId;
        response.b.haPermissionResp.operation = request.b.haPermissionReq.operation;
        response.b.haPermissionResp.status = status;
        response.b.haPermissionResp.permissionEpoch =
            request.b.haPermissionReq.permissionEpoch;
        panic_if(!sendReliable(response),
                 "HA permission status retry queue full reqId={}", request.h.reqId);
    }

    bool handle(const CoherenceMessage &msg) {
        ha.setAtomicTick(tickRef);
        retryHAOutputs();
        using EventKind = cc::ha::HAController::EventKind;
        const uint32_t sourceParticipant = participant(msg.h.srcNode, msg.h.srcSocket);
        switch (msg.h.type) {
          case CoherenceMessageType::OuterFenceReq:
            if (msg.h.flags & CFLAG_ORDER_INJECT) {
                CoherenceMessage response;
                armOrderInjection(msg, nodeId, socketId, tickRef, response, true);
                panic_if(!sendReliable(response), "HA injection confirmation queue full");
                return true;
            }
            ha.processOuterFence(msg);
            return true;
          case CoherenceMessageType::AtomicAck:
            if (msg.h.flags & CFLAG_ACCEPTED) return false;
            if (ha.processAtomicAck(msg) &&
                msg.b.atomicAck.retireThrough >= msg.h.reqId) {
                CoherenceMessage out = msg;
                out.h.flags |= CFLAG_ACCEPTED;
                out.h.srcNode = nodeId; out.h.srcSocket = socketId;
                out.h.dstNode = msg.h.srcNode; out.h.dstSocket = msg.h.srcSocket;
                panic_if(!sendReliable(out), "HA atomic ACK confirmation queue full");
            }
            return true;
          case CoherenceMessageType::ReservationReleaseReq: {
            ha.processReservationRelease(msg);
            CoherenceMessage out=msg; out.h.type=CoherenceMessageType::ReservationReleaseResp;
            out.h.srcNode=nodeId; out.h.srcSocket=socketId;
            out.h.dstNode=msg.h.srcNode; out.h.dstSocket=msg.h.srcSocket;
            sendReliable(out); drainActions(); return true;
          }
          case CoherenceMessageType::AtomicReq: {
            const uint64_t id=allocInternalReqId();
            RequestContext context;
            context.atomic=true; context.atomicWire=msg;
            context.orderWire=msg;
            context.requesterNode=msg.h.srcNode; context.requesterSocket=msg.h.srcSocket;
            context.address=msg.h.homeLinePa; context.wireReqId=msg.h.reqId;
            context.operation=HAOperation::Write;
            if(requests.size()>=maxActive) {
                CoherenceMessage out; out.h=msg.h;
                out.h.type=CoherenceMessageType::AtomicResp;
                out.h.srcNode=nodeId; out.h.srcSocket=socketId;
                out.h.dstNode=msg.h.srcNode; out.h.dstSocket=msg.h.srcSocket;
                out.b.atomicResp.op=msg.b.atomicReq.op;
                out.b.atomicResp.size=msg.b.atomicReq.size;
                out.b.atomicResp.sessionId=msg.b.atomicReq.sessionId;
                out.b.atomicResp.status=AtomicStatus::RetryableBusy;
                sendReliable(out); return true;
            }
            requests.emplace(id,context);
            cc::ha::HAController::Request request(msg.h.homeLinePa,sourceParticipant,
                cc::ha::HAController::RequestKind::Atomic,id);
            request.atomicWire=msg;
            ha.submit(request); drainActions(); return true;
          }
          case CoherenceMessageType::HAPermissionReq: {
            CoherenceMessage replay;
            if (ha.replayOuterOrder(msg, replay)) {
                panic_if(!sendReliable(replay), "HA ordered permission replay queue full");
                return true;
            }
            const auto &body = msg.b.haPermissionReq;
            if (msg.b.haPermissionReq.operation != HAOperation::Read &&
                msg.b.haPermissionReq.operation != HAOperation::Write) {
                sendPermissionStatus(msg, HAStatus::InvalidArgument);
                return true;
            }
            if (body.reserved[0] > 1 ||
                (body.operation == HAOperation::Read && body.reserved[0]) ||
                std::any_of(body.reserved + 1, body.reserved + 7,
                            [](uint8_t value) { return value != 0; })) {
                sendPermissionStatus(msg, HAStatus::InvalidArgument);
                return true;
            }
            const WireRequestKey wireKey{msg.h.srcNode, msg.h.srcSocket,
                msg.h.homeLinePa, msg.h.reqId, msg.b.haPermissionReq.operation,
                msg.b.haPermissionReq.permissionEpoch};
            for (const auto &done : completedPermissions) {
                if (!(done.key < wireKey) && !(wireKey < done.key)) {
                    const bool hasData = msg.b.haPermissionReq.operation == HAOperation::Write;
                    if (done.byteMask != msg.b.haPermissionReq.byteMask ||
                        done.fullLineValid != (body.reserved[0] == 1) ||
                        done.hasData != hasData ||
                        std::memcmp(done.requestData.data(),
                                    msg.b.haPermissionReq.data, 64) != 0)
                        sendPermissionStatus(msg, HAStatus::InvalidArgument);
                    else
                        panic_if(!sendReliable(done.response),
                                 "HA completed response retry queue full reqId={}",
                                 msg.h.reqId);
                    return true;
                }
            }
            auto pendingWire = wireRequests.find(wireKey);
            if (pendingWire != wireRequests.end()) {
                auto pending = requests.find(pendingWire->second);
                if (pending == requests.end() ||
                    !samePermissionPayload(pending->second, msg))
                    sendPermissionStatus(msg, HAStatus::InvalidArgument);
                return true;
            }
            if (requests.size() >= maxActive) {
                sendPermissionStatus(msg, HAStatus::RetryableBusy);
                return true;
            }
            const uint64_t internalId = allocInternalReqId();
            RequestContext context;
            context.orderWire = msg;
            context.requesterNode = msg.h.srcNode;
            context.requesterSocket = msg.h.srcSocket;
            context.address = msg.h.homeLinePa;
            context.wireReqId = msg.h.reqId;
            context.operation = msg.b.haPermissionReq.operation;
            context.epoch = msg.b.haPermissionReq.permissionEpoch;
            context.byteMask = msg.b.haPermissionReq.byteMask;
            context.fullLineValid = body.reserved[0] == 1;
            const std::array<uint8_t, 64> zeroPayload{};
            if ((context.operation == HAOperation::Read && context.byteMask != 0) ||
                (context.operation == HAOperation::Read &&
                 std::memcmp(msg.b.haPermissionReq.data,
                             zeroPayload.data(), 64) != 0) ||
                (context.operation == HAOperation::Write && context.byteMask == 0)) {
                sendPermissionStatus(msg, HAStatus::InvalidArgument);
                return true;
            }
            if (context.operation == HAOperation::Write) {
                std::memcpy(context.data.data(), msg.b.haPermissionReq.data, 64);
                context.hasData = true;
            }
            requests[internalId] = context;
            wireRequests[wireKey] = internalId;
            if (TracePerfPolicy::get().shouldEmit("ubio-ha-phase"))
                LogInfo("UBIO", "[HA-PHASE] phase=home_receive tick={} internalId={} "
                    "wireReqId={} requester={}:{} home={}:{} pa=0x{:x} op={}",
                    tickRef, internalId, context.wireReqId,
                    context.requesterNode, context.requesterSocket, nodeId,
                    socketId, context.address,
                    context.operation == HAOperation::Read ? "read" : "write");
            cc::ha::HAController::Request orderedRequest{
                msg.h.homeLinePa, sourceParticipant,
                context.operation == HAOperation::Read
                    ? cc::ha::HAController::RequestKind::Read
                    : cc::ha::HAController::RequestKind::Write,
                internalId,
                context.hasData
                    ? cc::ha::HAController::Payload{context.data, true}
                    : cc::ha::HAController::Payload{},
                context.byteMask, context.fullLineValid};
            orderedRequest.orderWire = msg;
            const bool accepted = ha.submit(orderedRequest);
            (void)accepted; // a false submit emits Reject, which still needs its context
            drainActions();
            return true;
          }
          case CoherenceMessageType::ClearReq: {
            if (!cc::testonly::haClearStamp(msg.h.order)) return false;
            const auto receipt = completedHAClears.find(
                {msg.h.homeLinePa, msg.h.srcNode, msg.h.srcSocket, msg.h.reqId});
            CoherenceMessage out = msg;
            out.h.type = CoherenceMessageType::ClearResp;
            out.h.srcNode = nodeId; out.h.srcSocket = socketId;
            out.h.dstNode = msg.h.srcNode; out.h.dstSocket = msg.h.srcSocket;
            out.b.clearResp = UBClearRespBody{};
            out.b.clearResp.accepted = receipt != completedHAClears.end() &&
                cc::testonly::sameClearRequest(receipt->second, msg);
            panic_if(!sendReliable(out), "TEST-ONLY HA Clear response queue full");
            return true;
          }
          case CoherenceMessageType::HAPermissionAck: {
            if (msg.h.flags & CFLAG_ACCEPTED) return false;
            uint64_t internalId = 0;
            auto expected = expectedResponses.find(responseKey(
                CoherenceMessageType::HAPermissionAck, msg));
            if (expected == expectedResponses.end()) {
                if (msg.h.order.seq && msg.b.haPermissionAck.status == HAStatus::Ok &&
                    ha.completedOuterInstall(msg)) {
                    CoherenceMessage out = msg; out.h.flags |= CFLAG_ACCEPTED;
                    out.h.srcNode = nodeId; out.h.srcSocket = socketId;
                    out.h.dstNode = msg.h.srcNode; out.h.dstSocket = msg.h.srcSocket;
                    panic_if(!sendReliable(out), "HA duplicate install confirmation queue full");
                }
                return true;
            }
            auto request = requests.find(expected->second);
            if (request == requests.end() ||
                msg.h.srcNode != request->second.requesterNode ||
                msg.h.srcSocket != request->second.requesterSocket ||
                msg.b.haPermissionAck.operation != request->second.operation ||
                msg.b.haPermissionAck.status != HAStatus::Ok ||
                msg.b.haPermissionAck.permissionEpoch != request->second.epoch)
                return true;
            internalId = expected->second;
            expectedResponses.erase(expected);
            if (TracePerfPolicy::get().shouldEmit("ubio-ha-phase"))
                LogInfo("UBIO", "[HA-PHASE] phase=install_ack_receive tick={} "
                    "internalId={} wireReqId={} requester={}:{} home={}:{} "
                    "pa=0x{:x}", tickRef, internalId,
                    request->second.wireReqId, request->second.requesterNode,
                    request->second.requesterSocket, nodeId, socketId,
                    msg.h.homeLinePa);
            ha.accept({EventKind::InstallAck, msg.h.homeLinePa, sourceParticipant,
                       internalId, {}, false, false});
            if (cc::testonly::haClearStamp(msg.h.order)) {
                const auto key = std::make_tuple(msg.h.homeLinePa, msg.h.srcNode,
                                                msg.h.srcSocket, msg.h.reqId);
                if (!completedHAClears.count(key)) completedHAClearFifo.push_back(key);
                completedHAClears[key] = cc::testonly::haClearRequest(msg);
                // FIFO retains the most recent actual installs regardless of
                // address. Key-order eviction could delete this very install
                // before its first Clear reached Home (round 510 on 2n2s).
                while (completedHAClearFifo.size() > 256) {
                    completedHAClears.erase(completedHAClearFifo.front());
                    completedHAClearFifo.pop_front();
                }
            }
            if (msg.h.order.seq) {
                CoherenceMessage out = msg; out.h.flags |= CFLAG_ACCEPTED;
                out.h.srcNode = nodeId; out.h.srcSocket = socketId;
                out.h.dstNode = msg.h.srcNode; out.h.dstSocket = msg.h.srcSocket;
                panic_if(!sendReliable(out), "HA install confirmation queue full");
            }
            drainActions();
            return true;
          }
          case CoherenceMessageType::HAPresenceProbeResp: {
            uint64_t internalId = 0;
            auto expected = expectedResponses.find(responseKey(
                CoherenceMessageType::HAPresenceProbeResp, msg));
            if (expected == expectedResponses.end()) return true;
            internalId = expected->second;
            if (msg.b.haPresenceProbeResp.status != HAStatus::Ok ||
                msg.b.haPresenceProbeResp.action != HAProbeAction::Query) {
                expectedResponses.erase(expected);
                ha.accept({msg.b.haPresenceProbeResp.status == HAStatus::RetryableBusy
                               ? EventKind::RetryableBusy : EventKind::Unavailable,
                           msg.h.homeLinePa, sourceParticipant,
                           internalId, {}, false, false});
                drainActions();
                return true;
            }
            expectedResponses.erase(expected);
            ha.accept({EventKind::ProbeResponse, msg.h.homeLinePa, sourceParticipant,
                       internalId, {},
                       msg.b.haPresenceProbeResp.present != 0, false});
            drainActions();
            return true;
          }
          case CoherenceMessageType::RecallResp: {
            uint64_t internalId = 0;
            if (!takeExpected(CoherenceMessageType::RecallResp, msg, internalId))
                return true;
            if (TracePerfPolicy::get().shouldEmit("ubio-ha-phase"))
                LogInfo("UBIO", "[HA-PHASE] phase=owner_data_receive tick={} "
                    "internalId={} source={}:{} home={}:{} pa=0x{:x}",
                    tickRef, internalId, msg.h.srcNode, msg.h.srcSocket,
                    nodeId, socketId, msg.h.homeLinePa);
            const bool ackReceived =
                (msg.h.flags & static_cast<uint32_t>(CFLAG_ACCEPTED)) != 0;
            const bool dataReturned =
                (msg.h.flags & static_cast<uint32_t>(CFLAG_DATA_RETURNED)) != 0;
            const bool hasRecallData =
                (msg.h.flags & static_cast<uint32_t>(CFLAG_HAS_DATA)) != 0;
            if (!ackReceived || dataReturned != hasRecallData) {
                ha.accept({EventKind::Unavailable, msg.h.homeLinePa, sourceParticipant,
                           internalId, {}, false, false});
                drainActions();
                return true;
            }
            cc::ha::HAController::Payload payload;
            if (msg.h.flags & static_cast<uint32_t>(CFLAG_HAS_DATA)) {
                auto it = requests.find(internalId);
                if (it != requests.end()) {
                    std::memcpy(it->second.data.data(), msg.b.recallResp.data, 64);
                    it->second.hasData = true;
                }
                std::memcpy(payload.bytes.data(), msg.b.recallResp.data, 64);
                payload.valid = true;
                if (TracePerfPolicy::get().shouldEmit("ubio-ha-data")) {
                    uint64_t w0 = 0;
                    std::memcpy(&w0, msg.b.recallResp.data, sizeof(w0));
                    LogInfo("UBIO", "[HA-DATA] phase=owner_receive pa=0x{:x} "
                        "internalId={} source={}:{} sharers={} w0=0x{:x}",
                        msg.h.homeLinePa, internalId, msg.h.srcNode,
                        msg.h.srcSocket, traceSharers(msg.h.homeLinePa),
                        w0);
                }
            }
            if (!ackReceived) {
                ha.accept({EventKind::Unavailable, msg.h.homeLinePa, sourceParticipant,
                           internalId, {}, false, false});
                drainActions();
                return true;
            }
            ha.accept({dataReturned && payload.valid ? EventKind::OwnerData
                                                     : EventKind::OwnerNoData,
                       msg.h.homeLinePa, sourceParticipant, internalId, payload,
                       true, dataReturned && payload.valid});
            drainActions();
            return true;
          }
          case CoherenceMessageType::InvalidateAck: {
            auto revoke=pendingTokenRevokes.find(msg.h.reqId);
            if(revoke!=pendingTokenRevokes.end()) {
                const auto pending=revoke->second;
                const auto &sent=pending.message;
                if(msg.h.srcNode!=sent.h.dstNode || msg.h.srcSocket!=sent.h.dstSocket ||
                   msg.h.epoch!=sent.h.epoch || !(msg.h.flags&CFLAG_ATOMIC_CHILD) ||
                   msg.b.invalidateReq.parentAtomicReqId!=sent.b.invalidateReq.parentAtomicReqId ||
                   msg.b.invalidateReq.parentSessionId!=sent.b.invalidateReq.parentSessionId) return true;
                LogInfo("UBIO", "[ATOMIC-REVOKE] phase=REVOKE_ACK home={}:{} tick={} line=0x{:x} node={} socket={} child={} token={} epoch={}",
                    nodeId,socketId,tickRef,msg.h.homeLinePa,msg.h.srcNode,msg.h.srcSocket,msg.h.reqId,
                    sent.b.invalidateReq.parentAtomicReqId,msg.h.epoch);
                pendingTokenRevokes.erase(revoke);
                cc::ha::HAController::Event event;
                event.kind=EventKind::ReservationAck; event.address=msg.h.homeLinePa;
                event.node=sourceParticipant; event.requestId=pending.parent;
                event.token=sent.b.invalidateReq.parentAtomicReqId;
                ha.accept(event); drainActions(); return true;
            }
            uint64_t internalId = 0;
            if (!takeExpected(CoherenceMessageType::InvalidateAck, msg, internalId))
                return true;
            if (TracePerfPolicy::get().shouldEmit("ubio-ha-phase"))
                LogInfo("UBIO", "[HA-PHASE] phase=invalidate_ack_receive tick={} "
                    "internalId={} source={}:{} home={}:{} pa=0x{:x}",
                    tickRef, internalId, msg.h.srcNode, msg.h.srcSocket,
                    nodeId, socketId, msg.h.homeLinePa);
            ha.accept({EventKind::InvalidateAck, msg.h.homeLinePa, sourceParticipant,
                       internalId, {}, false, false});
            drainActions();
            return true;
          }
          case CoherenceMessageType::WritebackReq: {
            CoherenceMessage replay;
            if (ha.replayOuterOrder(msg, replay)) {
                panic_if(!sendReliable(replay), "HA ordered publication replay queue full");
                return true;
            }
            auto rejectWriteback = [this, &msg]() {
                CoherenceMessage response;
                response.h.type = CoherenceMessageType::WritebackResp;
                response.h.srcNode = nodeId; response.h.srcSocket = socketId;
                response.h.dstNode = msg.h.srcNode; response.h.dstSocket = msg.h.srcSocket;
                response.h.homeLinePa = msg.h.homeLinePa;
                response.h.localLinePa = msg.h.localLinePa;
                response.h.reqId = msg.h.reqId;
                response.b.writebackResp.success = false;
                panic_if(!sendReliable(response),
                         "HA writeback reject retry queue full reqId={}", msg.h.reqId);
            };
            // Atomic data visibility owns the line until Commit. An older
            // publication cannot overwrite the evaluated transaction buffer.
            bool evaluatedAtomic=false;
            for(const auto &r:requests) {
                if(r.second.atomic && r.second.address==msg.h.homeLinePa &&
                   r.second.hasData) evaluatedAtomic=true;
            }
            if(evaluatedAtomic && msg.b.writebackReq.parentInvalidateReqId==0) {
                rejectWriteback(); return true;
            }
            for (const auto &done : completedHAWritebacks) {
                if (!UbioBackstoreHost::sameDataEnvelope(done.request, msg)) continue;
                if (UbioBackstoreHost::sameDataRequest(done.request, msg))
                    panic_if(!sendReliable(done.response),
                             "HA writeback replay queue full reqId={}", msg.h.reqId);
                else
                    rejectWriteback();
                return true;
            }
            // HA directory entries do not carry the UBCC permission epoch, so
            // this adapter cannot validate StoreCommit's exact tuple. Reject it
            // explicitly rather than routing it through owner writeback state.
            const bool publication = msg.b.writebackReq.kind ==
                UBWritebackKind::InternalPublication &&
                msg.b.writebackReq.disposition == UBWriteDisposition::MemoryOnly;
            if (msg.b.writebackReq.kind != UBWritebackKind::OwnerWriteback &&
                !publication) {
                rejectWriteback();
                return true;
            }
            const bool keep = msg.b.writebackReq.disposition ==
                UBWriteDisposition::KeepClean;
            if ((!publication && msg.b.writebackReq.kind != UBWritebackKind::OwnerWriteback) ||
                (msg.b.writebackReq.disposition != UBWriteDisposition::DropOwner &&
                 !keep && !publication) || !msg.b.writebackReq.hasData ||
                msg.b.writebackReq.byteMask != ~uint64_t{0}) {
                rejectWriteback();
                return true;
            }
            for (const auto &pending : writebacks) {
                if (pending.second.address != msg.h.homeLinePa) continue;
                if (UbioBackstoreHost::sameDataRequest(pending.second.request, msg)) {
                    for (const auto &output : pendingHAOutputs)
                        if (output.retireWriteback == pending.first)
                            panic_if(!sendReliable(output.message),
                                     "HA pending writeback replay queue full reqId={}",
                                     msg.h.reqId);
                    return true;
                }
                rejectWriteback();
                return true;
            }
            // A node release cannot race an active install. Internal HN
            // publication is different: a recall may be waiting on that exact
            // replacement to finish, so it must retain its memory-only path.
            if (!publication && ha.busy(msg.h.homeLinePa)) {
                rejectWriteback();
                return true;
            }
            if (!ha.acceptOuterOrder(msg)) { rejectWriteback(); return true; }
            const uint64_t internalId = allocInternalReqId();
            cc::ha::HAController::Payload payload;
            if (msg.b.writebackReq.hasData) {
                std::memcpy(payload.bytes.data(), msg.b.writebackReq.data, 64);
                payload.valid = true;
                if (TracePerfPolicy::get().shouldEmit("ubio-ha-data")) {
                    uint64_t w0 = 0;
                    std::memcpy(&w0, msg.b.writebackReq.data, sizeof(w0));
                    LogInfo("UBIO", "[HA-DATA] phase=writeback_receive pa=0x{:x} "
                        "source={}:{} sharers={} keep={} w0=0x{:x}",
                        msg.h.homeLinePa, msg.h.srcNode, msg.h.srcSocket,
                        traceSharers(msg.h.homeLinePa),
                        (msg.h.flags & static_cast<uint32_t>(CFLAG_KEEP_AS_CLEAN)) ? 1 : 0,
                        w0);
                }
            }
            if (!payload.valid) {
                CoherenceMessage response;
                response.h.type = CoherenceMessageType::WritebackResp;
                response.h.srcNode = nodeId; response.h.srcSocket = socketId;
                response.h.dstNode = msg.h.srcNode; response.h.dstSocket = msg.h.srcSocket;
                response.h.homeLinePa = msg.h.homeLinePa;
                response.h.localLinePa = msg.h.localLinePa;
                response.h.reqId = msg.h.reqId;
                response.b.writebackResp.success = false;
                panic_if(!sendReliable(response),
                         "HA no-payload writeback retry queue full reqId={}", msg.h.reqId);
                return true;
            }
            cc::ha::HAController::Event publicationEvent{EventKind::Writeback, msg.h.homeLinePa,
                       sourceParticipant, internalId, payload,
                       keep,
                        msg.b.writebackReq.hasData != 0, publication};
            publicationEvent.orderWire = msg;
            ha.accept(publicationEvent);
            writebacks[internalId] = {msg.h.srcNode, msg.h.srcSocket,
                                       msg.h.homeLinePa, msg.h.reqId, msg};
            drainActions();
            return true;
          }
          case CoherenceMessageType::EvictReq: {
            if (TracePerfPolicy::get().shouldEmit("ubio-ha-data"))
                LogInfo("UBIO", "[HA-DATA] phase=evict_receive pa=0x{:x} "
                    "source={}:{} sharers_before={}", msg.h.homeLinePa,
                    msg.h.srcNode, msg.h.srcSocket,
                    traceSharers(msg.h.homeLinePa));
            ha.accept({EventKind::Evict, msg.h.homeLinePa, sourceParticipant,
                       msg.h.reqId, {}, false, false});
            CoherenceMessage response;
            response.h.type = CoherenceMessageType::EvictResp;
            response.h.srcNode = nodeId; response.h.srcSocket = socketId;
            response.h.dstNode = msg.h.srcNode; response.h.dstSocket = msg.h.srcSocket;
            response.h.homeLinePa = msg.h.homeLinePa; response.h.reqId = msg.h.reqId;
            response.b.evictResp.success = true;
            panic_if(!sendReliable(response), "HA evict response retry queue full");
            return true;
          }
          case CoherenceMessageType::PeerExit:
            ha.accept({EventKind::PeerExit, ha.directory().config().base,
                       sourceParticipant, 0, {}, false, false});
            drainActions();
            return true;
          default:
            return false;
        }
    }

    void drainActions() {
        ha.setAtomicTick(tickRef);
        using ActionKind = cc::ha::HAController::ActionKind;
        retryHAOutputs();
        while (ha.hasAction()) {
            const auto action = ha.popAction();
            auto contextIt = requests.find(action.requestId);
            if(action.kind==ActionKind::RevokeReservation) {
                const auto &t=action.token;
                CoherenceMessage out;
                out.h.type=CoherenceMessageType::InvalidateReq;
                out.h.srcNode=out.h.homeNode=nodeId;
                out.h.srcSocket=out.h.homeSocket=socketId;
                out.h.dstNode=out.h.targetNode=t.holder.node;
                out.h.dstSocket=t.holder.socket;
                out.h.homeLinePa=action.address;
                out.h.localLinePa=addressMap.buildDsmPA(t.holder.node,nodeId,
                    addressMap.dsmOffset(action.address),socketId);
                out.h.reqId=nextControlSeq++ | (1ULL<<62); out.h.epoch=t.epoch;
                out.h.flags=CFLAG_ATOMIC_CHILD|CFLAG_LINE_RELEASED;
                out.b.invalidateReq.parentAtomicReqId=t.id;
                out.b.invalidateReq.parentSessionId=t.holder.session;
                out.b.invalidateReq.predecessorEpoch=t.epoch;
                out.b.invalidateReq.monitorCpu=t.monitor.cpu;
                out.b.invalidateReq.monitorContext=t.monitor.context;
                out.b.invalidateReq.monitorGeneration=t.monitor.generation;
                pendingTokenRevokes.emplace(out.h.reqId,PendingTokenRevoke{out,action.requestId,tickRef+1000000});
                const char *reason=t.reason==ReservationReleaseReason::Expiry ? "expiry":
                    t.reason==ReservationReleaseReason::Write ? "write":
                    t.reason==ReservationReleaseReason::Permission ? "permission":"owner";
                LogInfo("UBIO", "[ATOMIC-REVOKE] phase=RESERVATION_REVOKE home={}:{} tick={} line=0x{:x} node={} socket={} child={} token={} epoch={} reason={} cpu={} context={} generation={} turnGeneration={}",
                    nodeId,socketId,tickRef,action.address,t.holder.node,t.holder.socket,out.h.reqId,t.id,t.epoch,
                    reason,t.monitor.cpu,t.monitor.context,t.monitor.generation,t.turnGeneration);
                panic_if(!sendReliable(out),"HA reservation revoke output full");
                continue;
            }
            if(action.kind==ActionKind::AtomicResult) {
                if(contextIt==requests.end()) continue;
                const auto context=contextIt->second;
                CoherenceMessage out;
                out.h=context.atomicWire.h; out.h.type=CoherenceMessageType::AtomicResp;
                out.h.srcNode=nodeId; out.h.srcSocket=socketId;
                out.h.dstNode=context.requesterNode; out.h.dstSocket=context.requesterSocket;
                out.h.epoch=action.atomicResult.committedEpoch;
                out.b.atomicResp=action.atomicResult;
                panic_if(!sendReliable(out),"HA atomic result output full");
                // This wire context is never an installation dependency.
                eraseRequest(action.requestId);
                atomicPublishBusyInjected.erase(action.requestId);
                continue;
            }
            if (action.kind == ActionKind::FetchMemory) {
                const bool queued = host.dsmData.readData(
                    action.address, tickRef,
                    [this, action](DsmDataStatus status, const uint8_t *data) {
                        auto it = requests.find(action.requestId);
                        if (it == requests.end()) return;
                        pendingDsmRetries.erase({action.address, action.requestId});
                        const bool zeroFill = status == DsmDataStatus::NotWritten;
                        if (status == DsmDataStatus::Ok && data) {
                            std::memcpy(it->second.data.data(), data, 64);
                            it->second.hasData = true;
                        } else if (zeroFill) {
                            it->second.data.fill(0);
                            it->second.hasData = true;
                        }
                        cc::ha::HAController::Payload payload;
                        if (status == DsmDataStatus::Ok && data) {
                            std::memcpy(payload.bytes.data(), data, 64);
                            payload.valid = true;
                        } else if (zeroFill) {
                            payload.bytes.fill(0);
                            payload.valid = true;
                        }
                        if (TracePerfPolicy::get().shouldEmit("ubio-ha-data")) {
                            uint64_t w0 = 0;
                            if (payload.valid)
                                std::memcpy(&w0, payload.bytes.data(), sizeof(w0));
                            LogInfo("UBIO", "[HA-DATA] phase=memory_fetch pa=0x{:x} "
                                "internalId={} status={} sharers={} w0=0x{:x}",
                                action.address, action.requestId,
                                static_cast<int>(status),
                                traceSharers(action.address), w0);
                        }
                        ha.accept({payload.valid
                                       ? cc::ha::HAController::EventKind::OwnerData
                                       : (status == DsmDataStatus::RetryableBusy
                                          ? cc::ha::HAController::EventKind::RetryableBusy
                                          : cc::ha::HAController::EventKind::Unavailable),
                                   action.address, action.source, action.requestId,
                                   payload, payload.valid, false});
                        drainActions();
                    });
                if (!queued && requests.count(action.requestId)) {
                    pendingDsmRetries.insert({action.address, action.requestId});
                    ha.accept({cc::ha::HAController::EventKind::RetryableBusy,
                               action.address, action.source, action.requestId,
                               {}, false, false});
                }
                continue;
            }
            if (action.kind == ActionKind::Commit || action.kind == ActionKind::Release) {
                if (action.kind == ActionKind::Commit && contextIt != requests.end()) {
                    const auto &context = contextIt->second;
                    if (TracePerfPolicy::get().shouldEmit("ubio-ha-phase"))
                        LogInfo("UBIO", "[HA-PHASE] phase=home_commit tick={} "
                            "internalId={} wireReqId={} requester={}:{} "
                            "home={}:{} pa=0x{:x}", tickRef, action.requestId,
                            context.wireReqId, context.requesterNode,
                            context.requesterSocket, nodeId, socketId,
                            action.address);
                }
                if (action.kind == ActionKind::Release) eraseRequest(action.requestId);
                continue;
            }
            if (action.kind == ActionKind::PersistMemory) {
                const char *tc=std::getenv("E2E_TC");
                if(contextIt!=requests.end() && contextIt->second.atomic && tc && std::string(tc)=="248" &&
                   atomicPublishBusyInjected.insert(action.requestId).second) {
                    LogInfo("UBIO", "[ATOMIC-INJECT] phase=PUBLISH_RETRY home={}:{} reqId={} tick={}",nodeId,socketId,action.requestId,tickRef);
                    pendingDsmRetries.insert({action.address,action.requestId});
                    continue;
                }
                panic_if(!action.data.valid,
                         "HA persistence action lacks data reqId={}", action.requestId);
                const auto payload = action.data;
                if (TracePerfPolicy::get().shouldEmit("ubio-ha-data")) {
                    uint64_t w0 = 0;
                    std::memcpy(&w0, payload.bytes.data(), sizeof(w0));
                    LogInfo("UBIO", "[HA-DATA] phase=persist_submit pa=0x{:x} "
                        "internalId={} source={} sharers={} w0=0x{:x}",
                        action.address, action.requestId, action.source,
                        traceSharers(action.address), w0);
                }
                if (contextIt != requests.end()) {
                    const auto &context = contextIt->second;
                    if (TracePerfPolicy::get().shouldEmit("ubio-ha-phase"))
                        LogInfo("UBIO", "[HA-PHASE] phase=persist_start tick={} "
                            "internalId={} wireReqId={} requester={}:{} "
                            "home={}:{} pa=0x{:x}", tickRef, action.requestId,
                            context.wireReqId, context.requesterNode,
                            context.requesterSocket, nodeId, socketId,
                            action.address);
                }
                const bool queued = host.dsmData.writeDataAsync(
                    action.address, payload.bytes.data(), tickRef,
                    [this, action](DsmDataStatus status) {
                        const bool isWriteback = writebacks.count(action.requestId) != 0;
                        if (!isWriteback && requests.count(action.requestId) == 0) return;
                        pendingDsmRetries.erase({action.address, action.requestId});
                        if (status != DsmDataStatus::Ok) {
                            if (isWriteback) {
                                const auto wb = writebacks.at(action.requestId);
                                ha.accept({cc::ha::HAController::EventKind::WritebackFailed,
                                           action.address, action.source,
                                           action.requestId, {}, false, false});
                                CoherenceMessage response;
                                response.h.type = CoherenceMessageType::WritebackResp;
                                response.h.srcNode = nodeId; response.h.srcSocket = socketId;
                                response.h.dstNode = wb.node; response.h.dstSocket = wb.socket;
                                response.h.homeLinePa = wb.address;
                                response.h.localLinePa = wb.address;
                                response.h.reqId = wb.wireReqId;
                                response.b.writebackResp.success = false;
                                panic_if(!sendReliable(response, 0, false, false,
                                                       action.requestId),
                                         "HA writeback failure response queue full");
                            } else {
                                if (status == DsmDataStatus::RetryableBusy)
                                    pendingDsmRetries.insert(
                                        {action.address, action.requestId});
                                ha.accept({status == DsmDataStatus::RetryableBusy
                                               ? cc::ha::HAController::EventKind::RetryableBusy
                                               : cc::ha::HAController::EventKind::Unavailable,
                                           action.address, action.source, action.requestId,
                                           {}, false, false});
                                if (status != DsmDataStatus::RetryableBusy)
                                    drainActions();
                            }
                            return;
                        }
                        auto requestIt = requests.find(action.requestId);
                        if (requestIt != requests.end()) {
                            const auto &context = requestIt->second;
                            if (TracePerfPolicy::get().shouldEmit("ubio-ha-phase"))
                                LogInfo("UBIO", "[HA-PHASE] phase=persist_complete "
                                    "tick={} internalId={} wireReqId={} "
                                    "requester={}:{} home={}:{} pa=0x{:x}",
                                    tickRef, action.requestId,
                                    context.wireReqId, context.requesterNode,
                                    context.requesterSocket, nodeId, socketId,
                                    action.address);
                        }
                        ha.accept({cc::ha::HAController::EventKind::PersistenceComplete,
                                   action.address, action.source, action.requestId,
                                   {}, false, false});
                        drainActions();
                        auto wbIt = writebacks.find(action.requestId);
                        if (wbIt != writebacks.end()) {
                            CoherenceMessage response;
                            response.h.type = CoherenceMessageType::WritebackResp;
                            response.h.srcNode = nodeId; response.h.srcSocket = socketId;
                            response.h.dstNode = wbIt->second.node;
                            response.h.dstSocket = wbIt->second.socket;
                            response.h.homeLinePa = wbIt->second.address;
                            response.h.localLinePa = wbIt->second.address;
                            response.h.reqId = wbIt->second.wireReqId;
                            response.b.writebackResp.success = true;
                            panic_if(!sendReliable(response, 0, false, false,
                                                   action.requestId),
                                     "HA writeback success response queue full");
                        }
                    });
                if (!queued) {
                    const bool isWriteback = writebacks.count(action.requestId) != 0;
                    if (isWriteback) {
                        const auto wb = writebacks.at(action.requestId);
                        ha.accept({cc::ha::HAController::EventKind::WritebackFailed,
                                   action.address, action.source,
                                   action.requestId, {}, false, false});
                        CoherenceMessage response;
                        response.h.type = CoherenceMessageType::WritebackResp;
                        response.h.srcNode = nodeId; response.h.srcSocket = socketId;
                        response.h.dstNode = wb.node; response.h.dstSocket = wb.socket;
                        response.h.homeLinePa = wb.address; response.h.reqId = wb.wireReqId;
                        response.b.writebackResp.success = false;
                        panic_if(!sendReliable(response, 0, false, false,
                                               action.requestId),
                                 "HA writeback busy response queue full");
                    } else if (requests.count(action.requestId)) {
                        pendingDsmRetries.insert({action.address, action.requestId});
                        ha.accept({cc::ha::HAController::EventKind::RetryableBusy,
                                   action.address, action.source, action.requestId,
                                   {}, false, false});
                    }
                }
                continue;
            }
            // A failure can reject a transaction while sibling probe/invalidate
            // actions for it are already queued.  Those stale actions are safe
            // to discard; callbacks and queue draining must not dereference a
            // context that has since been released.
            if (contextIt == requests.end()) continue;
            const RequestContext &context = contextIt->second;
            const uint32_t recipient = action.kind == ActionKind::FetchOwner
                ? action.source : action.target;
            const uint32_t recipientNode = participantNode(recipient);
            const bool permissionResponse = action.kind == ActionKind::GrantRead ||
                action.kind == ActionKind::GrantWrite || action.kind == ActionKind::Reject;
            const uint16_t recipientSocket = permissionResponse
                ? context.requesterSocket : participantSocket(recipient);
            CoherenceMessage out;
            out.h.srcNode = nodeId; out.h.srcSocket = socketId;
            out.h.order = context.orderWire.h.order;
            out.h.dstNode = recipientNode;
            out.h.dstSocket = recipientSocket;
            out.h.homeNode = nodeId; out.h.homeSocket = socketId;
            out.h.seqNum = nextControlSeq++;
            out.h.requesterNode = context.requesterNode;
            out.h.targetNode = recipientNode;
            out.h.homeLinePa = action.address;
            out.h.localLinePa = addressMap.buildDsmPA(
                recipientNode, nodeId, addressMap.dsmOffset(action.address), socketId);
            // Owner controls use a Home-unique transaction ID: two requester
            // sockets can legitimately allocate the same wire request ID.
            out.h.reqId = permissionResponse ? context.wireReqId : action.requestId;
            if(context.atomic && (action.kind==ActionKind::FetchOwner ||
                                   action.kind==ActionKind::Invalidate)) {
                out.h.flags |= CFLAG_ATOMIC_CHILD;
                AtomicChildContext child;
                child.parentAtomicReqId=context.wireReqId;
                child.parentSessionId=context.atomicWire.b.atomicReq.sessionId;
                child.predecessorEpoch=context.epoch;
                if(action.kind==ActionKind::FetchOwner)
                    static_cast<AtomicChildContext&>(out.b.recallReq)=child;
                else static_cast<AtomicChildContext&>(out.b.invalidateReq)=child;
            }
            if (action.kind == ActionKind::FetchOwner) {
                out.h.type = CoherenceMessageType::RecallReq;
                out.h.flags |= static_cast<uint32_t>(CFLAG_HAS_DATA);
                // Only a read owner-fetch may downgrade the holder to shared.
                // A write acquire must recall uniquely so a dirty holder returns
                // its data; marking it read-recall would downgrade without data
                // and silently lose the last write (singleton latest).
                if (context.operation == HAOperation::Read)
                    out.h.flags |= static_cast<uint32_t>(CFLAG_IS_READ_RECALL);
            } else if (action.kind == ActionKind::Invalidate) {
                out.h.type = CoherenceMessageType::InvalidateReq;
                // Bind HA's real Home-internal fanout ID before selecting its
                // ACK. It is not the requester's wire permission request ID.
                for (auto &i : g_orderInjections) {
                    if (i.argument != 2 ||
                        !matchesOrderInjection(i, out.h.order, out.h.homeLinePa)) continue;
                    panic_if(i.bound && i.targetReq != out.h.reqId,
                             "HA injection fanout changed transaction");
                    i.bound = true; i.targetReq = out.h.reqId;
                    i.targetSeq = out.h.order.seq;
                    i.targetGeneration = out.h.order.stream.generation;
                    i.targetMask |= uint64_t{1} << recipientNode;
                }
            } else if (action.kind == ActionKind::Probe) {
                out.h.type = CoherenceMessageType::HAPresenceProbeReq;
                out.b.haPresenceProbeReq.action = HAProbeAction::Query;
                out.b.haPresenceProbeReq.expectedEpoch = context.epoch;
            } else if (action.kind == ActionKind::GrantRead ||
                       action.kind == ActionKind::GrantWrite ||
                       action.kind == ActionKind::Reject) {
                out.h.type = CoherenceMessageType::HAPermissionResp;
                out.b.haPermissionResp.operation = context.operation;
                out.b.haPermissionResp.status = action.kind == ActionKind::Reject
                    ? (action.permanentReject ? HAStatus::Denied : HAStatus::RetryableBusy)
                    : HAStatus::Ok;
                out.b.haPermissionResp.permissionEpoch = context.epoch;
                // UseLocal: the requester is the singleton holder and already
                // owns the latest line; the grant is permission-only and must
                // not carry the (partial) request payload as if it were final.
                const bool useLocal =
                    action.grantMode == cc::ha::HAController::GrantMode::UseLocal;
                out.b.haPermissionResp.reserved[0] = useLocal ? 1 : 0;
                if (!useLocal) {
                    if (action.data.valid) {
                        out.b.haPermissionResp.hasData = 1;
                        std::memcpy(out.b.haPermissionResp.data,
                                    action.data.bytes.data(), 64);
                    } else if (context.hasData) {
                        out.b.haPermissionResp.hasData = 1;
                        std::memcpy(out.b.haPermissionResp.data,
                                    context.data.data(), 64);
                    }
                }
                if (action.kind == ActionKind::GrantRead &&
                    TracePerfPolicy::get().shouldEmit("ubio-ha-data")) {
                    uint64_t w0 = 0;
                    std::memcpy(&w0, out.b.haPermissionResp.data, sizeof(w0));
                    LogInfo("UBIO", "[HA-DATA] phase=grant_read pa=0x{:x} "
                        "internalId={} requester={}:{} sharers={} w0=0x{:x}",
                        action.address, action.requestId, context.requesterNode,
                        context.requesterSocket,
                        traceSharers(action.address), w0);
                }
                panic_if(!useLocal && action.kind == ActionKind::GrantRead &&
                         !out.b.haPermissionResp.hasData,
                         "HA GrantRead missing 64-byte data pa=0x%lx requester=%u reqId=%lu",
                          action.address, context.requesterNode, context.wireReqId);
                panic_if(!useLocal && action.kind == ActionKind::GrantWrite &&
                          !out.b.haPermissionResp.hasData,
                          "HA GrantWrite missing final data pa=0x%lx requester=%u reqId=%lu",
                          action.address, context.requesterNode, context.wireReqId);
            } else {
                continue;
            }
            CoherenceMessageType responseType = CoherenceMessageType::ReadReq;
            bool expectsResponse = true;
            if (action.kind == ActionKind::FetchOwner)
                responseType = CoherenceMessageType::RecallResp;
            else if (action.kind == ActionKind::Invalidate)
                responseType = CoherenceMessageType::InvalidateAck;
            else if (action.kind == ActionKind::Probe)
                responseType = CoherenceMessageType::HAPresenceProbeResp;
            else if (action.kind == ActionKind::GrantRead || action.kind == ActionKind::GrantWrite)
                responseType = CoherenceMessageType::HAPermissionAck;
            else
                expectsResponse = false;
            if (expectsResponse)
                expectedResponses[{responseType, out.h.dstNode, out.h.dstSocket,
                                   out.h.homeLinePa, out.h.reqId}] = action.requestId;
            const bool sent = host.routeControlToTarget(out);
            if (!sent) {
                warn("HA action send unavailable type={} reqId={} target={}",
                     coherenceMsgTypeName(out.h.type), out.h.reqId, out.h.dstNode);
                panic_if(!queueHAOutput(out, action.requestId,
                                       action.kind == ActionKind::Reject,
                                       action.kind == ActionKind::GrantRead ||
                                       action.kind == ActionKind::GrantWrite ||
                                       action.kind == ActionKind::Reject),
                         "HA output retry queue full reqId={}", out.h.reqId);
                continue;
            }
            if ((action.kind == ActionKind::GrantRead ||
                 action.kind == ActionKind::GrantWrite ||
                 action.kind == ActionKind::Reject) &&
                requests.count(action.requestId))
                rememberPermission(context, out);
            const char *phase = nullptr;
            if (action.kind == ActionKind::FetchOwner) phase = "recall_send";
            else if (action.kind == ActionKind::Invalidate) phase = "invalidate_send";
            else if (action.kind == ActionKind::GrantRead ||
                     action.kind == ActionKind::GrantWrite) phase = "grant_send";
            if (phase && TracePerfPolicy::get().shouldEmit("ubio-ha-phase")) {
                LogInfo("UBIO", "[HA-PHASE] phase={} tick={} internalId={} "
                        "wireReqId={} requester={}:{} home={}:{} target={}:{} "
                        "pa=0x{:x}", phase, tickRef, action.requestId,
                        context.wireReqId, context.requesterNode,
                        context.requesterSocket, nodeId, socketId,
                        out.h.dstNode, out.h.dstSocket, action.address);
            }
            if (action.kind == ActionKind::Reject)
                eraseRequest(action.requestId);
        }
    }

    void advance() {
        retryHAOutputs();
        if (!pendingDsmRetries.empty()) {
            const auto retry = *pendingDsmRetries.begin();
            pendingDsmRetries.erase(pendingDsmRetries.begin());
            ha.retryTransient(retry.first, retry.second);
        }
        drainActions();
        ha.pumpOuterFences(nodeId, socketId, [this](const CoherenceMessage &response) {
            const bool sent = host.routeControlToTarget(response);
            if (sent) LogInfo("UBIO", "[HOME-FENCE] phase=RESP controller=ha home={}:{} "
                "node={} socket={} fence={} cut={}", nodeId, socketId,
                response.h.dstNode, response.h.dstSocket,
                response.b.outerFenceResp.fence.id, response.b.outerFenceResp.fence.cut);
            return sent;
        });
    }
};

bool
handleUbccMessage(UBCCController &ubcc, UbioBackstoreHost &host, int nid, int sid,
                  const CoherenceMessage &msg,
                  CoherenceMessage &response, bool &hasResponse)
{
    hasResponse = false;

    // Ordinary admission owns stable order identity even across a protocol
    // retry. Control/Clear/ACK/fence bypass this finite demand table.
    if (!ubcc.acceptOuterOrder(msg)) return true;

    switch (msg.h.type) {
      case CoherenceMessageType::OuterFenceReq:
        if (msg.h.flags & CFLAG_ORDER_INJECT) {
            armOrderInjection(msg, nid, sid, host.tickRef, response);
            hasResponse = true;
            return true;
        }
        ubcc.processOuterFence(msg);
        return true;
      case CoherenceMessageType::AtomicReq:
        ubcc.processAtomicRequest(msg);
        return true;
      case CoherenceMessageType::AtomicAck:
        if (msg.h.flags & CFLAG_ACCEPTED) return false;
        if (ubcc.processAtomicAck(msg) &&
            msg.b.atomicAck.retireThrough >= msg.h.reqId) {
            response = msg;
            response.h.flags |= CFLAG_ACCEPTED;
            response.h.srcNode = nid; response.h.srcSocket = sid;
            response.h.dstNode = msg.h.srcNode; response.h.dstSocket = msg.h.srcSocket;
            hasResponse = true;
        }
        return true;
      case CoherenceMessageType::ReservationReleaseReq:
        ubcc.processReservationRelease(msg);
        return true;
      case CoherenceMessageType::ReadReq: {
        if(msg.b.readReq.recoveryVersion!=0 && msg.b.readReq.recoveryVersion!=cc::ru::WireVersion) {
            response.h=msg.h;response.h.type=CoherenceMessageType::ReadResp;
            response.h.srcNode=nid;response.h.srcSocket=sid;
            response.h.dstNode=msg.h.srcNode;response.h.dstSocket=msg.h.srcSocket;
            response.h.flags=0;response.b.readResp=UBReadRespBody{};
            response.b.readResp.recoveryVersion=cc::ru::WireVersion;
            response.b.readResp.status=cc::ru::ReadStatus::RecoveryBlocked;
            hasResponse=true;return true;
        }
        if(host.waitAfter(msg)) {
            response.h=msg.h;response.h.type=CoherenceMessageType::ReadResp;
            response.h.srcNode=nid;response.h.srcSocket=sid;
            response.h.dstNode=msg.h.srcNode;response.h.dstSocket=msg.h.srcSocket;
            response.h.flags=0;response.b.readResp=UBReadRespBody{};
            response.b.readResp.recoveryVersion=cc::ru::WireVersion;
            response.b.readResp.status=cc::ru::ReadStatus::WaitAfter;
            hasResponse=true;return true;
        }
        // Its real Clear already committed. A much later duplicate request
        // must not resurrect a grant after the transport's small replay cache
        // rotated; HomeOrder owns this identity until consumed retirement.
        if (ubcc.outerOrderCompleted(msg)) return true;
        for (const auto &completed : host.completedDataResponses) {
            if (!UbioBackstoreHost::sameDataEnvelope(completed.request, msg))
                continue;
            if (UbioBackstoreHost::sameDataRequest(completed.request, msg)) {
                response = completed.response;
                hasResponse = true;
            } else {
                response.h.type = CoherenceMessageType::ReadResp;
                response.h.srcNode = nid; response.h.srcSocket = sid;
                response.h.dstNode = msg.h.srcNode;
                response.h.dstSocket = msg.h.srcSocket;
                response.h.homeLinePa = msg.h.homeLinePa;
                response.h.epoch = msg.h.epoch;
                response.h.reqId = msg.h.reqId;
                response.b.readResp.grantType = -1;
                hasResponse = true;
            }
            return true;
        }
        for (const auto &pending : host.pendingDataRequests) {
            if (!UbioBackstoreHost::sameDataEnvelope(pending.second, msg))
                continue;
            if (!UbioBackstoreHost::sameDataRequest(pending.second, msg)) {
                response.h.type = CoherenceMessageType::ReadResp;
                response.h.srcNode = nid; response.h.srcSocket = sid;
                response.h.dstNode = msg.h.srcNode;
                response.h.dstSocket = msg.h.srcSocket;
                response.h.homeLinePa = msg.h.homeLinePa;
                response.h.reqId = msg.h.reqId;
                response.b.readResp.grantType = -1;
                hasResponse = true;
            }
            return true;
        }
        if (host.dataTxnPending(msg))
            return true;
        if (!host.hasDataResponseCredit()) {
            response.h=msg.h;response.h.type=CoherenceMessageType::ReadResp;
            response.h.srcNode=nid;response.h.srcSocket=sid;
            response.h.dstNode=msg.h.srcNode;response.h.dstSocket=msg.h.srcSocket;
            response.h.flags=0;response.b.readResp=UBReadRespBody{};
            response.b.readResp.recoveryVersion=cc::ru::WireVersion;
            response.b.readResp.status=cc::ru::ReadStatus::RetryLater;
            hasResponse=true;return true;
        }
        if (host.dataWritePending(msg.h.homeLinePa))
            return true;
        UBCC_OuterReqType reqType =
            ((msg.h.flags & static_cast<uint32_t>(CFLAG_WRITE_INTENT)) ||
             msg.b.readReq.neededPerm == 1)
                ? UBCC_OuterReqType::GlobalReadUnique
                : UBCC_OuterReqType::GlobalReadShared;

        cc::Tick grantVisibleTick = 0;
        cc::Tick sentinelVisibleTick = 0;
        bool recallNeeded = false;
        int recallOwnerNode = -1;
        GrantDataSource dataSource = GrantDataSource::HomeMemory;
        uint64_t authEpoch = 0;
        uint64_t grantEpoch = 0;

        auto grant = ubcc.splitReadKnown(msg) ? UBCC_OuterGrantType::SplitRequired : ubcc.processOuterRequest(
            msg.h.homeLinePa, reqType,
            (msg.h.flags & static_cast<uint32_t>(CFLAG_WRITE_INTENT)) != 0,
            msg.h.requesterNode, msg.h.srcSocket,
            msg.h.epoch, msg.h.reqId,
            &grantVisibleTick, &sentinelVisibleTick,
            &recallNeeded, &recallOwnerNode,
            &dataSource, &authEpoch, &grantEpoch, &msg);

        if (static_cast<int>(grant) < 0) {
            response.h=msg.h;
            response.h.type=CoherenceMessageType::ReadResp;
            response.h.srcNode=nid; response.h.srcSocket=sid;
            response.h.dstNode=msg.h.srcNode; response.h.dstSocket=msg.h.srcSocket;
            response.h.flags=0;
            response.b.readResp=UBReadRespBody{};
            response.b.readResp.recoveryVersion=cc::ru::WireVersion;
            const bool split=grant==UBCC_OuterGrantType::SplitRequired &&
                msg.b.readReq.recoveryVersion==cc::ru::WireVersion &&
                (msg.b.readReq.capabilities & cc::ru::SplitCapability) &&
                ubcc.rememberSplitRead(msg);
            response.b.readResp.status=split ? cc::ru::ReadStatus::SplitRequired : cc::ru::ReadStatus::RetryLater;
            hasResponse=true;
            return true;
        }

        int pendingInvCount = ubcc.getPendingInvalidationCount(msg.h.homeLinePa);
        uint64_t pendingInvMask = ubcc.getPendingInvalidationMask(msg.h.homeLinePa);
        uint64_t committedEpoch = ubcc.getEpochForLine(msg.h.homeLinePa);
        cc::glob::DataBlock grantData(64);
        // Transaction-owned data does not require a new home-memory access.
        // Otherwise ReadResp waits for the configured DSM data-line delay.
        // 1. Outstanding grant data (recall-sourced, highest priority)
        // 2. Immediate grant data (G_S+RS fast path)
        // Priority: transaction payload > immediate grant data > authoritative
        // home memory. No PA-keyed software data cache participates.
        // If DSM persistence is pending for this PA, defer with RetryableBusy.
        bool hasGrantData = false;
        hasGrantData =
            ubcc.copyOutstandingGrantData(msg.h.homeLinePa, grantData) ||
            ubcc.copyImmediateGrantData(msg.h.homeLinePa, grantData);

        response.h.type = CoherenceMessageType::ReadResp;
        response.h.order = msg.h.order;
        response.h.srcNode = nid;
        response.h.srcSocket = sid;               // v4-dual-socket: home socket plane
        response.h.dstNode = msg.h.srcNode;
        response.h.dstSocket = msg.h.srcSocket;
        response.h.homeNode = nid;
        response.h.homeSocket = sid;              // v4-dual-socket: home socket plane
        response.h.requesterNode = msg.h.requesterNode;
        response.h.homeLinePa = msg.h.homeLinePa;
        response.h.epoch = msg.h.epoch;
        response.h.reqId = msg.h.reqId;
        response.h.flags = hasGrantData ? static_cast<uint32_t>(CFLAG_HAS_DATA) : 0;
        response.b.readResp.grantType = static_cast<int8_t>(grant);
        response.b.readResp.dataSource = static_cast<int8_t>(dataSource);
        response.b.readResp.pendingInvCount = pendingInvCount;
        response.b.readResp.grantVisibleTick = grantVisibleTick;
        response.b.readResp.sentinelVisibleTick = sentinelVisibleTick;
        response.b.readResp.recallNeeded = recallNeeded;
        response.b.readResp.recallOwnerNode = recallOwnerNode;
        response.b.readResp.authEpoch = authEpoch;
        response.b.readResp.grantEpoch = grantEpoch;
        response.b.readResp.committedEpoch = committedEpoch;
        response.b.readResp.pendingInvMask = pendingInvMask;
        if (hasGrantData) {
            std::memcpy(response.b.readResp.grantData, grantData.data, 64);
        }
        if (hasGrantData) {
            hasResponse = true;
        } else {
            host.scheduleReadResponse(msg, response);
        }
        return true;
      }

      case CoherenceMessageType::WritebackReq: {
        if (ubcc.outerOrderCompleted(msg)) {
            response.h = msg.h;
            response.h.type = CoherenceMessageType::WritebackResp;
            response.h.srcNode = nid; response.h.srcSocket = sid;
            response.h.dstNode = msg.h.srcNode; response.h.dstSocket = msg.h.srcSocket;
            response.b.writebackResp.success = true;
            hasResponse = true;
            return true;
        }
        for (const auto &completed : host.completedDataResponses) {
            if (!UbioBackstoreHost::sameDataEnvelope(completed.request, msg))
                continue;
            if (!UbioBackstoreHost::sameDataRequest(completed.request, msg)) {
                response.h.type = CoherenceMessageType::WritebackResp;
                response.h.srcNode = nid; response.h.srcSocket = sid;
                response.h.dstNode = msg.h.srcNode; response.h.dstSocket = msg.h.srcSocket;
                response.h.homeLinePa = msg.h.homeLinePa; response.h.reqId = msg.h.reqId;
                response.b.writebackResp.success = false;
            } else {
                response = completed.response;
            }
            hasResponse = true;
            return true;
        }
        for (const auto &pending : host.pendingDataRequests) {
            if (!UbioBackstoreHost::sameDataEnvelope(pending.second, msg))
                continue;
            if (!UbioBackstoreHost::sameDataRequest(pending.second, msg)) {
                response.h.type = CoherenceMessageType::WritebackResp;
                response.h.srcNode = nid; response.h.srcSocket = sid;
                response.h.dstNode = msg.h.srcNode;
                response.h.dstSocket = msg.h.srcSocket;
                response.h.homeLinePa = msg.h.homeLinePa;
                response.h.reqId = msg.h.reqId;
                response.b.writebackResp.success = false;
                hasResponse = true;
            }
            return true;
        }
        const auto kind = msg.b.writebackReq.kind;
        const auto disposition = msg.b.writebackReq.disposition;
        if (kind == UBWritebackKind::OwnerWriteback &&
            !ubcc.prepareWritebackPersistence(msg.h.homeLinePa,
                msg.h.requesterNode, msg.h.epoch)) {
            response.h.type = CoherenceMessageType::WritebackResp;
            response.h.srcNode = nid; response.h.srcSocket = sid;
            response.h.dstNode = msg.h.srcNode; response.h.dstSocket = msg.h.srcSocket;
            response.h.homeLinePa = msg.h.homeLinePa;
            response.h.reqId = msg.h.reqId; response.h.epoch = msg.h.epoch;
            response.h.flags = static_cast<uint32_t>(CFLAG_DEFERRED);
            response.b.writebackResp.success = false;
            hasResponse = true;
            return true;
        }
        const bool keepAsClean = disposition == UBWriteDisposition::KeepClean;
        const bool validKind = kind == UBWritebackKind::OwnerWriteback ||
            kind == UBWritebackKind::StoreCommit ||
            kind == UBWritebackKind::InternalPublication;
        const bool validDisposition = kind == UBWritebackKind::StoreCommit
            || kind == UBWritebackKind::InternalPublication
            ? disposition == UBWriteDisposition::MemoryOnly
            : (disposition == UBWriteDisposition::DropOwner || keepAsClean);
        const bool validPayload = msg.b.writebackReq.hasData &&
            msg.b.writebackReq.byteMask != 0 &&
            (kind != UBWritebackKind::OwnerWriteback ||
             msg.b.writebackReq.byteMask == ~uint64_t{0});
        const bool exactStoreOwner = kind != UBWritebackKind::StoreCommit ||
            ubcc.processStoreCommit(msg.h.homeLinePa, msg.h.requesterNode,
                                    msg.h.epoch);
        const bool validInternalIdentity =
            kind != UBWritebackKind::InternalPublication ||
            (msg.h.requesterNode == static_cast<uint16_t>(-1) && msg.h.epoch == 0);
        const bool validParent = msg.b.writebackReq.parentInvalidateReqId == 0
            ? msg.b.writebackReq.parentInvalidateEpoch == 0
            : (kind == UBWritebackKind::InternalPublication &&
               msg.b.writebackReq.byteMask == ~uint64_t{0} &&
               msg.h.homeNode == nid && msg.h.homeSocket == sid);
        const int currentOwner = ubcc.getOwnerForLine(msg.h.homeLinePa);
        const bool plausibleOwner = kind != UBWritebackKind::OwnerWriteback ||
            currentOwner < 0 || currentOwner == msg.h.requesterNode;
        if (!validKind || !validDisposition || !validPayload || !exactStoreOwner ||
            !validInternalIdentity || !validParent ||
            !plausibleOwner) {
            response.h.type = CoherenceMessageType::WritebackResp;
            response.h.srcNode = nid; response.h.srcSocket = sid;
            response.h.dstNode = msg.h.srcNode; response.h.dstSocket = msg.h.srcSocket;
            response.h.homeLinePa = msg.h.homeLinePa; response.h.epoch = msg.h.epoch;
            response.h.reqId = msg.h.reqId; response.b.writebackResp.success = false;
            hasResponse = true;
            return true;
        }
        if (msg.b.writebackReq.hasData &&
            host.scheduleWritebackResponse(msg, keepAsClean)) {
            return true;
        }
        bool success = !msg.b.writebackReq.hasData &&
            ubcc.processWriteback(msg.h.homeLinePa, msg.h.requesterNode,
                                  msg.h.epoch, keepAsClean);
        response.h.type = CoherenceMessageType::WritebackResp;
        response.h.srcNode = nid;
        response.h.srcSocket = sid;
        response.h.dstNode = msg.h.srcNode;
        response.h.dstSocket = msg.h.srcSocket;
        response.h.homeLinePa = msg.h.homeLinePa;
        response.h.epoch = msg.h.epoch;
        response.h.reqId = msg.h.reqId;
        response.b.writebackResp.success = success;
        hasResponse = true;
        return true;
      }

      case CoherenceMessageType::EvictReq: {
        const auto &prior=msg.b.evictReq.predecessor;
        const bool admitted=!prior.reqId || host.ruAfterLedger.admit(msg.h.srcNode,msg.h.homeLinePa,prior);
        const bool replay=prior.reqId && host.ruAfterLedger.done(msg.h.srcNode,msg.h.homeLinePa,prior);
        bool success = admitted && (replay || ubcc.processEvict(
            msg.h.homeLinePa, msg.h.requesterNode, msg.h.epoch));
        if(success && prior.reqId) {
            host.ruAfterLedger.complete(msg.h.srcNode,msg.h.homeLinePa,prior);
            host.wakeAfter();
        }
        response.h.type = CoherenceMessageType::EvictResp;
        response.h.srcNode = nid;
        response.h.srcSocket = sid;
        response.h.dstNode = msg.h.srcNode;
        response.h.dstSocket = msg.h.srcSocket;
        response.h.homeLinePa = msg.h.homeLinePa;
        response.h.epoch = msg.h.epoch;
        response.h.reqId = msg.h.reqId;
        response.b.evictResp.success = success;
        hasResponse = true;
        return true;
      }

      case CoherenceMessageType::UpgradeReq: {
        const bool handled = handleOuterUpgradeWire(ubcc, nid, sid, msg, response, hasResponse);
        if (hasResponse && (response.h.flags & CFLAG_ACCEPTED) &&
            response.b.upgradeResp.upgradeTargetMask) {
            for (auto &i : g_orderInjections) {
                if (i.argument != 2 || i.bound || msg.h.srcNode != i.node ||
                    msg.h.srcSocket != i.requesterSocket ||
                    !matchesOrderInjection(i, msg.h.order, msg.h.homeLinePa)) continue;
                i.bound = true; i.targetSeq = msg.h.order.seq;
                i.targetGeneration = msg.h.order.stream.generation;
                i.targetReq = msg.h.reqId; i.targetMask = response.b.upgradeResp.upgradeTargetMask;
                LogInfo("UBIO", "[ORDER-INJECT] phase=BIND session={} node={} cpu={} "
                    "contextGeneration={} orderSeq={} round={} epoch={} line={} reqId={} targetMask={}",
                    i.session, i.node, i.cpu, i.targetGeneration, i.targetSeq, i.round,
                    i.epoch, msg.h.homeLinePa, i.targetReq, i.targetMask);
            }
        }
        return handled;
      }

      case CoherenceMessageType::UpgradeDoneReq: {
        bool accepted = ubcc.processOuterUpgradeDone(
            msg.h.homeLinePa, msg.h.requesterNode, msg.h.epoch, msg.h.reqId, msg.h.srcSocket);
        response.h.type = CoherenceMessageType::UpgradeDoneResp;
        response.h.order = msg.h.order;
        response.h.srcNode = nid;
        response.h.srcSocket = sid;
        response.h.dstNode = msg.h.srcNode;
        response.h.dstSocket = msg.h.srcSocket;
        response.h.homeLinePa = msg.h.homeLinePa;
        response.h.epoch = msg.h.epoch;
        response.h.reqId = msg.h.reqId;
        response.b.upgradeDoneResp.accepted = accepted;
        hasResponse = true;
        return true;
      }

      case CoherenceMessageType::ClearReq: {
        // TEST-ONLY bounded receipt for actual accepted Clear tuples. A later
        // cached-store stage can replay the OLD wire request, never fabricate a
        // grant or reapply data. Preserve the exact identity past the old W.
        const bool queueFault = cc::testonly::enabled() &&
            cc::testonly::queueAckStamp(msg.h.order);
        if (g_debugUbioPerf || g_evidenceEvents) {
            LogInfo("UBIO", "[HOME-CLEAR-INGRESS] home={}:{} src={}:{} "
                    "pa=0x{:x} reqId={}", nid, sid, msg.h.srcNode,
                    msg.h.srcSocket, msg.h.homeLinePa, msg.h.reqId);
        }
        if (g_debugUbioPerf) {
            LogDebug("UBIO",
                         "[DEBUG-UBIO-CLEAR] ubcc-enter nid={} type=ClearReq reqId={} pa=0x{:x} srcNode={} dstNode={} epoch={}",
                         nid, msg.h.reqId, msg.h.homeLinePa,
                         msg.h.srcNode, msg.h.dstNode, msg.h.epoch);
        }
        const bool replay = queueFault && ubcc.replayTestOnlyClearReceipt(msg, response);
        bool accepted = replay || ubcc.processClear(
            msg.h.homeLinePa, msg.h.requesterNode, msg.h.epoch, msg.h.reqId, msg.h.srcSocket);
        if(accepted) host.pruneDataResponses();
        if (replay) LogInfo("UBIO", "[TEST-ONLY-CLEAR-REPLAY] home={}:{} src={}:{} "
            "reqId={} epoch={} session={} generation={} orderSeq={} pa=0x{:x}",
            nid, sid, msg.h.srcNode, msg.h.srcSocket, msg.h.reqId, msg.h.epoch,
            msg.h.order.stream.session, msg.h.order.stream.generation,
            msg.h.order.seq, msg.h.homeLinePa);
        if (g_debugUbioPerf || g_evidenceEvents || !accepted) {
            LogInfo("UBIO", "[HOME-CLEAR-RESULT] home={}:{} src={}:{} "
                    "pa=0x{:x} epoch={} reqId={} accepted={}", nid, sid,
                    msg.h.srcNode, msg.h.srcSocket, msg.h.homeLinePa,
                    msg.h.epoch, msg.h.reqId, accepted ? 1 : 0);
        }
        if (!replay) {
            response.h.type = CoherenceMessageType::ClearResp;
            response.h.srcNode = nid;
            response.h.srcSocket = sid;
            response.h.dstNode = msg.h.srcNode;
            response.h.dstSocket = msg.h.srcSocket;
            response.h.homeLinePa = msg.h.homeLinePa;
            response.h.epoch = msg.h.epoch;
            response.h.reqId = msg.h.reqId;
            response.h.homeNode = nid;
            response.h.homeSocket = sid;
            response.h.order = msg.h.order;
            response.b.clearResp.accepted = accepted;
            if (queueFault && accepted) ubcc.rememberTestOnlyClearReceipt(msg, response);
        }
        if (g_debugUbioPerf) {
            LogDebug("UBIO",
                         "[DEBUG-UBIO-CLEAR] ubcc-exit nid={} type=ClearResp reqId={} pa=0x{:x} accepted={} dstNode={}",
                         nid, msg.h.reqId, msg.h.homeLinePa,
                         accepted ? 1 : 0, response.h.dstNode);
        }
        // Explicit lossless-oneway Clear still runs the exact same UBCC commit,
        // outstanding retirement, tombstone and waiter replay. It simply does
        // not create a ClearResp that the requester intentionally will not
        // consume.
        hasResponse = (msg.b.clearReq.reason != 1);
        return true;
      }

      case CoherenceMessageType::RecallResp: {
        if (ubcc.processAtomicChild(msg)) return true;
        // Failed control completion is not proof of clean absence. Preserve the
        // RECALL outstanding and its existing timeout/retry scheduler.
        const bool ackReceived =
            (msg.h.flags & static_cast<uint32_t>(CFLAG_ACCEPTED)) != 0;
        bool dataReturned = (msg.h.flags & static_cast<uint32_t>(CFLAG_DATA_RETURNED)) != 0;
        bool hasData = (msg.h.flags & static_cast<uint32_t>(CFLAG_HAS_DATA)) != 0;
        if (!ackReceived || dataReturned != hasData) {
            if (g_debugUbioPerf || g_evidenceEvents)
                LogInfo("UBIO", "[HOME-RECALL-RESULT] home={}:{} pa=0x{:x} "
                        "reqId={} accepted=0 reason={}", nid, sid,
                        msg.h.homeLinePa, msg.h.reqId,
                        !ackReceived ? "recall-failed" : "recall-payload-invalid");
            return true;
        }
        cc::glob::DataBlock db(64);
        if (hasData && dataReturned)
            std::memcpy(db.data, msg.b.recallResp.data, 64);
        // processRecallResponse expects ownerNode = the node that held the dirty
        // copy and responded. RecallResp.h.srcNode is the responder (owner).
        // Previously this passed msg.h.requesterNode (the Read requester), which
        // mismatched ost->targetNode in the recall validity check, leaving the
        // RECALL outstanding forever and blocking all future upgrades (TC16).
        ubcc.processRecallResponse(msg.h.homeLinePa, msg.h.srcNode,
                                    dataReturned, msg.h.epoch, msg.h.reqId,
                                    (hasData && dataReturned) ? &db : nullptr,
                                    ackReceived);
        return true;
      }

      case CoherenceMessageType::InvalidateAck:
        if (ubcc.processAtomicChild(msg)) return true;
        ubcc.processInvalidationAck(msg.h.homeLinePa, msg.h.requesterNode,
                                    msg.h.epoch, msg.h.reqId);
        return true;

      case CoherenceMessageType::QueryLineMetaReq: {
        uint64_t qEpoch = 0;
        int qOwnerNode = -1;
        UBCCMESIState qState = UBCCMESIState::G_I;
        bool qFound = false;
        ubcc.queryLineMeta(msg.h.homeLinePa, qEpoch, qOwnerNode, qState, qFound);
        if (!qFound && host.queryLineMetaFromBackstore(msg)) {
            return true;
        }
        response.h.type = CoherenceMessageType::QueryLineMetaResp;
        response.h.srcNode = nid;
        response.h.srcSocket = sid;
        response.h.dstNode = msg.h.srcNode;
        response.h.dstSocket = msg.h.srcSocket;
        response.h.homeLinePa = msg.h.homeLinePa;
        response.h.epoch = msg.h.epoch;
        response.h.reqId = msg.h.reqId;
        response.b.queryLineMetaResp.found = qFound;
        response.b.queryLineMetaResp.epoch = qEpoch;
        response.b.queryLineMetaResp.ownerNode = qOwnerNode;
        hasResponse = true;
        return true;
      }

      case CoherenceMessageType::HomeWritebackNotify:
        ubcc.processHomeWritebackNotify(msg.h.homeLinePa, msg.h.epoch);
        return true;

      default:
        return false;
    }
}

// Drain delayed messages whose fireTick has arrived. Each message is re-injected
// as if it were a fresh network ingress (fromNetwork=true) so it goes through
// the normal handleUbccMessage / forwarding path.
static void drainDelayedQueue(Port *gem5Port, Port *netPort, int nid, int sid,
                               UBCCController *ubcc, UbioBackstoreHost *host,
                               HomeVIAdapter *haAdapter, uint64_t tick) {
    while (!g_delayedQueue.empty() && g_delayedQueue.front().fireTick <= tick) {
        DelayedMsg dm = g_delayedQueue.front();
        g_delayedQueue.pop_front();
        const CoherenceMessage &coh = dm.coh;
        if (dm.deliveryEpoch) {
            auto &d = g_testDelivery[dm.deliveryNode * 4 + dm.deliveryCpu];
            panic_if(cc::testonly::load(d.epoch) != dm.deliveryEpoch,
                     "TEST-ONLY held wire target epoch changed before consumption");
            const auto observer = cc::testonly::load(d.observer);
            const auto count = __atomic_load_n(&g_testObservations[observer * 2 + 1], __ATOMIC_ACQUIRE);
            if (!cc::testonly::ready(d, dm.deliveryEpoch, coh.h.order.stream.generation,
                    coh.h.order.seq, tick, dm.deliveryStart, count)) {
                dm.fireTick = tick + 100000;
                insertDelayed(std::move(dm)); continue;
            }
            cc::testonly::store(d.targetGeneration, coh.h.order.stream.generation);
            cc::testonly::store(d.targetSeq, coh.h.order.seq);
            cc::testonly::store(d.targetReq, coh.h.reqId);
            cc::testonly::store(d.targetLine, coh.h.homeLinePa);
            cc::testonly::store(d.delay, tick - dm.deliveryStart);
            cc::testonly::store(d.released, 1);
            LogInfo("UBIO", "[ORDER-DELIVERY] phase=RELEASE testOnly=1 epoch={} fenceId={} "
                "contextGeneration={} orderSeq={} reqId={} line={} arrivalTick={} startTick={} "
                "releaseTick={} delayTicks={} observerProgress={}", dm.deliveryEpoch,
                cc::testonly::load(d.fence), coh.h.order.stream.generation, coh.h.order.seq,
                coh.h.reqId, coh.h.homeLinePa, dm.arrivalTick, dm.deliveryStart, tick,
                tick - dm.deliveryStart, count - cc::testonly::load(d.observerStart));
        }
        LogWarn("UBIO", "[UBFAULT-DELIVER] node={} rule='{}' action={} "
                       "type={} src={} dst={} pa=0x{:x} reqId={} "
                       "fireTick={} currentTick={}",
                     nid, dm.ruleName, faultActionName(dm.action),
                     coherenceMsgTypeName(coh.h.type), coh.h.srcNode,
                     coh.h.dstNode, coh.h.homeLinePa, coh.h.reqId,
                     dm.fireTick, tick);
        // Re-inject: if it was from network, process as network message; else as gem5 message.
        // We push through the same handleUbccMessage path.
        for (int rep = 0; rep < dm.faultCopies; ++rep) {
            // Delayed transit packets retain their explicit destination; a
            // source-side injection must not execute a remote request locally.
            if (coh.h.dstNode != nid || coh.h.dstSocket != sid) {
                panic_if(!sendCoh(netPort, tick, gidOf(nid, sid),
                    gidOf(coh.h.dstNode, coh.h.dstSocket), coh, true),
                    "delayed transit send failed reqId={}", coh.h.reqId);
                continue;
            }
            if (haAdapter) {
                if (haAdapter->handle(coh))
                    continue;
                if (dm.fromNetwork && isGem5Ingress(coh.h.type)) {
                    panic_if(!sendCoh(gem5Port, tick,
                                      gidOf(nid, sid), gidOf(nid, sid), coh),
                             "delayed HA network-to-gem5 send failed type={} reqId={}",
                             coherenceMsgTypeName(coh.h.type), coh.h.reqId);
                    continue;
                }
                panic_if(true, "delayed HA message unsupported type={} reqId={}",
                         coherenceMsgTypeName(coh.h.type), coh.h.reqId);
            }

            panic_if(!ubcc || !host,
                     "delayed legacy message lacks UBCC host type={} reqId={}",
                     coherenceMsgTypeName(coh.h.type), coh.h.reqId);
            CoherenceMessage response;
            bool hasResponse = false;
            bool handled = handleUbccMessage(*ubcc, *host, nid, sid, coh,
                                             response, hasResponse);
            if (hasResponse) ubcc->stampOuterResponse(response);
            if (dm.fromNetwork) {
                if (handled && hasResponse) {
                    sendCoh(netPort, tick, gidOf(nid, sid),
                            gidOf(coh.h.srcNode, coh.h.srcSocket), response, true);
                } else if (!handled && isGem5Ingress(coh.h.type)) {
                    sendCoh(gem5Port, tick,
                            gidOf(nid, sid), gidOf(nid, sid), coh);
                }
            } else {
                if (handled && hasResponse) {
                    sendCoh(gem5Port, tick,
                            gidOf(nid, sid), gidOf(nid, sid), response, false);
                }
            }
        }
    }
}

} // anonymous namespace

// Phase 0→3: Backstore schema selection (design §5, §11)
//
// Phase 3: H64 is now the PRODUCTION default when overflow_policy=spill.
// Legacy Schema A is retained behind explicit opt-in only.
// Schema C remains unwired.
enum class BackstoreSchemaMode {
    Disabled,
    LegacySchemaA,
    ExperimentalSchemaC,
    H64,
    Auto,
};

static const char*
backstoreSchemaModeName(BackstoreSchemaMode m) {
    switch (m) {
        case BackstoreSchemaMode::Disabled:           return "Disabled";
        case BackstoreSchemaMode::LegacySchemaA:      return "legacy_schema_a";
        case BackstoreSchemaMode::ExperimentalSchemaC: return "experimental_schema_c";
        case BackstoreSchemaMode::H64:                return "h64";
        case BackstoreSchemaMode::Auto:               return "Auto";
    }
    return "Unknown";
}

// Global schema selection (overridden by --backstore-schema=)
static BackstoreSchemaMode g_schemaMode = BackstoreSchemaMode::Auto;

// Global UBIO metadata DRAM config (Phase 0: capacity reporting)
static uint64_t g_metadataDramTotalBytes = 128ULL * 1024 * 1024; // default 128 MiB

int
main(int argc, char **argv)
{
    std::string gem5Ep;
    std::string netEp;
    std::vector<std::string> faultRuleArgs;
    int nid = 0;
    int sid = 0;
    // Evidence identity only. The testcase does not select protocol behavior;
    // every functional UBIO setting remains an independent argv option.
    int tc = 0;
    bool paBitsExplicit = false;
    bool sharersBitsExplicit = false;
    const char *readyValue = std::getenv("EP_WAIT_BLOOM_READY");
    const char *budgetValue = std::getenv("EP_BLOOM_READY_TIMEOUT_MS");

    for (int i = 1; i < argc; ++i) {
        // Resolve CLI before validating the legacy environment fallback.
        const std::string arg = argv[i];
        if (arg == "--wait-bloom-ready" || arg == "--bloom-ready-timeout-ms") {
            if (i + 1 == argc || argv[i + 1][0] == '-') {
                LogError("UBIO", "[UBIO-FATAL] {} requires a value", arg);
                return 1;
            }
            if (arg == "--wait-bloom-ready") readyValue = argv[++i];
            else budgetValue = argv[++i];
            continue;
        }
        if (arg.compare(0, 19, "--wait-bloom-ready=") == 0)
            readyValue = argv[i] + 19;
        if (arg.compare(0, 25, "--bloom-ready-timeout-ms=") == 0)
            budgetValue = argv[i] + 25;
        if (!std::strncmp(argv[i], "--node=", 7)) nid = std::atoi(argv[i] + 7);
        if (!std::strncmp(argv[i], "--socket=", 9)) sid = std::atoi(argv[i] + 9);
        if (!std::strncmp(argv[i], "--tc=", 5)) tc = std::atoi(argv[i] + 5);
        if (!std::strncmp(argv[i], "--num-sockets=", 14)) g_numSockets = std::atoi(argv[i] + 14);
        if (!std::strncmp(argv[i], "--num-nodes=", 12)) g_numNodes = std::atoi(argv[i] + 12);
        if (!std::strncmp(argv[i], "--home-controller=", 18)) {
            const char *p = argv[i] + 18;
            if (!std::strcmp(p, "ubcc")) g_homeControllerMode = HomeControllerMode::Ubcc;
            else if (!std::strcmp(p, "ha-vi")) g_homeControllerMode = HomeControllerMode::HaVi;
            else {
                LogError("UBIO", "[UBIO-FATAL] invalid --home-controller={} (valid: ubcc, ha-vi)", p);
                return 1;
            }
        }
        if (!std::strncmp(argv[i], "--ha-exact-base=", 16))
            g_haExactBase = std::strtoull(argv[i] + 16, nullptr, 0);
        if (!std::strncmp(argv[i], "--ha-exact-bytes=", 17))
            g_haExactBytes = std::strtoull(argv[i] + 17, nullptr, 0);
        if (!std::strncmp(argv[i], "--ha-max-active=", 16))
            g_haMaxActive = static_cast<size_t>(std::strtoull(argv[i] + 16, nullptr, 0));
        if (!std::strncmp(argv[i], "--ha-max-queue=", 15))
            g_haQueueDepth = static_cast<size_t>(std::strtoull(argv[i] + 15, nullptr, 0));
        if (!std::strncmp(argv[i], "--fault-rules=", 14)) {
            faultRuleArgs.emplace_back(argv[i] + 14);
        }
        // ResidentDir config (argv override env/defaults, §7.3)
        if (!std::strncmp(argv[i], "--bloom-bytes=", 14))
            g_rdcfg.bloom_bytes = (size_t)std::strtoull(argv[i] + 14, nullptr, 10);
        if (!std::strncmp(argv[i], "--sram-bytes=", 13))
            g_rdcfg.sram_bytes = (size_t)std::strtoull(argv[i] + 13, nullptr, 10);
        if (!std::strncmp(argv[i], "--pa-bits=", 10)) {
            g_rdcfg.pa_bits = std::atoi(argv[i] + 10);
            paBitsExplicit = true;
        }
        if (!std::strncmp(argv[i], "--sharers-bits=", 15)) {
            g_rdcfg.sharers_bits = std::atoi(argv[i] + 15);
            sharersBitsExplicit = true;
        }
        if (!std::strncmp(argv[i], "--epoch-bits=", 13))
            g_rdcfg.epoch_bits = std::atoi(argv[i] + 13);
        if (!std::strncmp(argv[i], "--ways=", 7))
            g_rdcfg.ways = std::atoi(argv[i] + 7);
        if (!std::strncmp(argv[i], "--set-bits=", 11))
            g_rdcfg.set_bits = std::atoi(argv[i] + 11);
        if (!std::strcmp(argv[i], "--allow-oversized-resident-dir-for-test"))
            g_rdcfg.allow_oversized_for_test = true;
        // UBCC runtime params
        if (!std::strncmp(argv[i], "--dram-delay-ps=", 16))
            g_dramDelayPs = std::strtoull(argv[i] + 16, nullptr, 10);
        if (!std::strncmp(argv[i], "--dsm-data-delay-ps=", 20))
            g_dsmDataDelayPs = std::strtoull(argv[i] + 20, nullptr, 10);
        if (!std::strncmp(argv[i], "--evidence-events=", 18))
            g_evidenceEvents = (std::atoi(argv[i] + 18) != 0);
        if (!std::strncmp(argv[i], "--batch-rs=", 11))
            g_batchRs = (std::atoi(argv[i] + 11) != 0);
        if (!std::strncmp(argv[i], "--dir-overflow-policy=", 22)) {
            const char *p = argv[i] + 22;
            if (!std::strcmp(p, "naive") || !std::strcmp(p, "naive-evict")) {
                g_overflowPolicy = ResidentOverflowPolicy::NaiveEvict;
            } else {
                g_overflowPolicy = ResidentOverflowPolicy::Spill;
            }
        }
        // Phase 3: H64 is now active — no longer fatal
        if (!std::strncmp(argv[i], "--backstore-schema=", 19)) {
            const char *p = argv[i] + 19;
            if (!std::strcmp(p, "h64") || !std::strcmp(p, "H64") ||
                !std::strcmp(p, "h64_future")) {
                g_schemaMode = BackstoreSchemaMode::H64;
            } else if (!std::strcmp(p, "experimental_schema_c") ||
                       !std::strcmp(p, "schema_c") ||
                       !std::strcmp(p, "legacy_schema_c")) {
                LogError("UBIO",
                    "[UBIO-FATAL] --backstore-schema={}: "
                    "Schema C exists in source but is not wired in ubio_main. "
                    "Use --backstore-schema=legacy_schema_a, h64, or disabled.", p);
                std::exit(1);
            } else if (!std::strcmp(p, "disabled") || !std::strcmp(p, "none"))
                g_schemaMode = BackstoreSchemaMode::Disabled;
            else if (!std::strcmp(p, "experimental_schema_a") ||
                     !std::strcmp(p, "schema_a") ||
                     !std::strcmp(p, "legacy_schema_a"))
                g_schemaMode = BackstoreSchemaMode::LegacySchemaA;
            else if (!std::strcmp(p, "auto"))
                g_schemaMode = BackstoreSchemaMode::Auto;
            else {
                LogError("UBIO",
                    "[UBIO-FATAL] --backstore-schema={}: unrecognized. "
                    "Valid: legacy_schema_a, h64, disabled, auto.", p);
                std::exit(1);
            }
        }
        // Phase 0: on-chip budget overrides (blc/desc only; group_index is fixed)
        if (!std::strncmp(argv[i], "--blc-bytes=", 12))
            g_rdcfg.blc_bytes = (size_t)std::strtoull(argv[i] + 12, nullptr, 10);
        if (!std::strncmp(argv[i], "--desc-scratch-bytes=", 21))
            g_rdcfg.desc_scratch_bytes = (size_t)std::strtoull(argv[i] + 21, nullptr, 10);
        // Phase 0: metadata DRAM capacity (for startup manifest)
        if (!std::strncmp(argv[i], "--metadata-dram-bytes=", 22))
            g_metadataDramTotalBytes = std::strtoull(argv[i] + 22, nullptr, 10);
    }

    if (!readyValue) readyValue = "0";
    if (!budgetValue) budgetValue = "120000";
    if (std::strcmp(readyValue, "0") && std::strcmp(readyValue, "1")) {
        LogError("UBIO", "[UBIO-FATAL] --wait-bloom-ready / EP_WAIT_BLOOM_READY must be 0 or 1");
        return 1;
    }
    const bool waitBloomReady = std::strcmp(readyValue, "1") == 0;
    // Wall-clock differences and the budget are uint64_t milliseconds.
    uint64_t startupBudgetMs = 0;
    for (const char *p = budgetValue; *p; ++p) {
        if (*p < '0' || *p > '9' ||
            startupBudgetMs > (std::numeric_limits<uint64_t>::max() - (*p - '0')) / 10) {
            LogError("UBIO", "[UBIO-FATAL] --bloom-ready-timeout-ms / EP_BLOOM_READY_TIMEOUT_MS must be a positive uint64 integer");
            return 1;
        }
        startupBudgetMs = startupBudgetMs * 10 + (*p - '0');
    }
    if (startupBudgetMs == 0) {
        LogError("UBIO", "[UBIO-FATAL] --bloom-ready-timeout-ms / EP_BLOOM_READY_TIMEOUT_MS must be positive");
        return 1;
    }

    if (g_homeControllerMode == HomeControllerMode::HaVi) {
        // VI owns coherence state exclusively in FlatBitmapDirectory.  Disable
        // every ResidentDir/H64 budget and metadata path before construction.
        g_schemaMode = BackstoreSchemaMode::Disabled;
        g_overflowPolicy = ResidentOverflowPolicy::NaiveEvict;
    }

    // Phase 0: Naive eviction never persists or probes metadata backstore,
    // so it has no use for Bloom bits.  However, GroupIndex[16] is always
    // an in-object member (4096 bytes).  We zero the bloom budget but
    // DO NOT zero group_index_bytes — the GroupIndex storage still exists
    // and must be counted in the on-chip budget.  (Previously zeroing
    // index_bytes caused total on-chip to exceed sram_bytes by 4 KiB.)
    if (g_rdcfg.bloom_bytes == 0) {
        // Keep group_index_bytes at its true value (4096); it reflects the real
        // in-object storage.  BLC and desc are not needed without bloom/backstore.
        g_rdcfg.blc_bytes = 0;
        g_rdcfg.desc_scratch_bytes = 0;
    }

    // Phase 3: resolve schema mode
    if (g_schemaMode == BackstoreSchemaMode::Auto) {
        // Phase 3: default spill → H64 (production); naive → Disabled
        if (g_overflowPolicy == ResidentOverflowPolicy::Spill)
            g_schemaMode = BackstoreSchemaMode::H64;
        else
            g_schemaMode = BackstoreSchemaMode::Disabled;
    }

    // Phase 3: budget constraints. H64 and LegacySchemaA both use
    // Bloom + ResidentDir; BLC/desc_scratch reserved for future H64 profile.
    // LegacySchemaA forces them to 0 (not implemented in Schema A).
    if (g_schemaMode == BackstoreSchemaMode::LegacySchemaA) {
        g_rdcfg.blc_bytes = 0;
        g_rdcfg.desc_scratch_bytes = 0;
    }

    // Phase 0: group_index_bytes must match the real allocation.
    // GroupIndex[16] is a fixed-size member (4096 B).  Any other value
    // would misrepresent the on-chip budget.  Tiny test configs
    // (sram < 64 KiB) are exempt from this check.
    {
        constexpr size_t kRealGroupIndexStorage = ResidentDir::BloomGroups
                                                  * sizeof(GroupIndex);
        static_assert(kRealGroupIndexStorage == 4096,
                      "GroupIndex[16] must be exactly 4096 bytes");
        if (g_rdcfg.sram_bytes >= 64 * 1024) {
            // For production configs: config value must match reality.
            size_t eff = g_rdcfg.effectiveGroupIndexBytes();
            if (eff != kRealGroupIndexStorage) {
                LogError("UBIO",
                    "[UBIO-FATAL] group_index_bytes={} must equal {} "
                    "(sizeof(GroupIndex)*BloomGroups). "
                    "Remove --group-index-bytes= override or use "
                    "--sram-bytes < 65536 for tiny test configs.",
                    eff, kRealGroupIndexStorage);
                std::exit(1);
            }
        }
    }

    // ── Debug gates: default-off, opt-in via env vars ─────────────────
    if (const char *env = std::getenv("UBIO_DEBUG_PERF")) {
        g_debugUbioPerf = (std::atoi(env) != 0);
        if (g_debugUbioPerf) LogDebug("UBIO", "[UBIO-DEBUG] perf tracing enabled");
    }
    bool ubccDebugClear = false;
    if (const char *env = std::getenv("UBCC_DEBUG_CLEAR")) {
        ubccDebugClear = (std::atoi(env) != 0);
    }

    const uint64_t totalPlanes = g_numNodes > 0 && g_numSockets > 0
        ? static_cast<uint64_t>(g_numNodes) *
              static_cast<uint64_t>(g_numSockets)
        : 0;
    if (g_numNodes <= 0 || g_numNodes > NodeAddressMap::MAX_NODES ||
        g_numSockets <= 0 || totalPlanes > 32) {
        LogError("UBIO", "[UBIO-FATAL] invalid topology numNodes={} "
                 "numSockets={} totalPlanes={} (expected 1..{} nodes and "
                 "1..32 planes)",
                 g_numNodes, g_numSockets, totalPlanes,
                 NodeAddressMap::MAX_NODES);
        return 1;
    }
    int nodeIdBits = 0;
    for (int maxNodeId = g_numNodes - 1; maxNodeId > 0; maxNodeId >>= 1)
        ++nodeIdBits;
    const int requiredPaBits = NodeAddressMap::NODE_ADDR_SHIFT + nodeIdBits;
    if (!paBitsExplicit)
        g_rdcfg.pa_bits = requiredPaBits;
    if (!sharersBitsExplicit)
        g_rdcfg.sharers_bits = std::max(8, g_numNodes);
    if (g_rdcfg.pa_bits < requiredPaBits || g_rdcfg.pa_bits > 44) {
        LogError("UBIO", "[UBIO-FATAL] pa_bits={} cannot represent {} nodes "
                 "with NODE_ADDR_SHIFT={} (required {}..44)",
                 g_rdcfg.pa_bits, g_numNodes, NodeAddressMap::NODE_ADDR_SHIFT,
                 requiredPaBits);
        return 1;
    }
    if (g_rdcfg.sharers_bits < g_numNodes || g_rdcfg.sharers_bits > 16) {
        LogError("UBIO", "[UBIO-FATAL] sharers_bits={} cannot represent {} "
                 "nodes (required {}..16)", g_rdcfg.sharers_bits, g_numNodes,
                 g_numNodes);
        return 1;
    }
    if (g_schemaMode == BackstoreSchemaMode::LegacySchemaA &&
        g_rdcfg.sharers_bits > 10) {
        LogError("UBIO", "[UBIO-FATAL] legacy_schema_a stores only 10 sharer "
                 "bits; configured sharers_bits={}. Use "
                 "--backstore-schema=h64.",
                 g_rdcfg.sharers_bits);
        return 1;
    }
    if ((g_schemaMode == BackstoreSchemaMode::LegacySchemaA ||
         g_schemaMode == BackstoreSchemaMode::H64) &&
        g_rdcfg.epoch_bits > 24) {
        LogError("UBIO", "[UBIO-FATAL] schema {} stores only 24 epoch bits; "
                 "configured epoch_bits={}",
                 backstoreSchemaModeName(g_schemaMode), g_rdcfg.epoch_bits);
        return 1;
    }
    if (nid < 0 || nid >= g_numNodes) {
        LogError("UBIO", "[UBIO-FATAL] --node={} out of range [0,{})",
                 nid, g_numNodes);
        return 1;
    }
    if (sid < 0 || sid >= g_numSockets) {
        LogError("UBIO", "[UBIO-FATAL] --socket={} out of range [0,{})",
                 sid, g_numSockets);
        return 1;
    }
    if (tc < 0) {
        LogError("UBIO", "[UBIO-FATAL] --tc={} must be non-negative", tc);
        return 1;
    }
    for (const auto &rules : faultRuleArgs) parseFaultRules(rules, nid);
    // Same grammar as --fault-rules, available to TC260/262 manifests without
    // inventing workload-only delays. These rules affect actual wire ingress.
    parseFaultRules(envOrEmpty("UBIO_FAULT_RULES"), nid);
    parseFaultRules(envOrEmpty("EP_ORDER_FAULT_RULES"), nid);
    // Directed presets use the same real wire queue and explicit trigger log.
    for (const auto &preset : std::vector<std::pair<const char *, const char *>>{
            {"UBIO_ORDER_CLEAR_DELAY_TICKS", "ClearReq"},
            {"UBIO_ORDER_INSTALL_DELAY_TICKS", "HAPermissionAck"},
            {"UBIO_ORDER_INVALIDATE_DELAY_TICKS", "InvalidateAck"},
            {"UBIO_ORDER_DATA_REORDER_TICKS", "WritebackReq"}}) {
        const char *value = std::getenv(preset.first);
        if (!value || !*value) continue;
        uint64_t delay = 0;
        panic_if(!parseUint64Field(value, 10, delay) || !delay,
                 "invalid {}", preset.first);
        const std::string action = std::string(preset.first) == "UBIO_ORDER_DATA_REORDER_TICKS"
            ? "reorder" : "delay";
        parseFaultRules(std::string(preset.first) + ":" + preset.second +
            ":-1:-1:0:" + action + ":" + value + ":1", nid);
    }

    const char *overflowPolicy =
        g_overflowPolicy == ResidentOverflowPolicy::NaiveEvict ? "naive" : "spill";
    std::cout << "[PROCESS-MANIFEST] {\"component\":\"ubio\",\"argv\":"
              << argvJson(argc, argv)
              << ",\"tc\":" << tc
              << ",\"node\":" << nid << ",\"socket\":" << sid
              << ",\"num_nodes\":" << g_numNodes
              << ",\"num_sockets\":" << g_numSockets
              << ",\"wait_bloom_ready\":" << (waitBloomReady ? 1 : 0)
              << ",\"bloom_ready_timeout_ms\":" << startupBudgetMs
              << ",\"resident_dir\":{\"bloom_bytes\":" << g_rdcfg.bloom_bytes
              << ",\"sram_bytes\":" << g_rdcfg.sram_bytes
              << ",\"ways\":" << g_rdcfg.ways
              << ",\"set_bits\":" << g_rdcfg.set_bits
              << ",\"pa_bits\":" << g_rdcfg.pa_bits
              << ",\"sharers_bits\":" << g_rdcfg.sharers_bits
              << ",\"epoch_bits\":" << g_rdcfg.epoch_bits << "}"
              << ",\"experimental_oversized_resident_dir\":"
              << (g_rdcfg.allow_oversized_for_test ? 1 : 0)
              << ",\"overflow_policy\":" << jsonQuote(overflowPolicy)
              << ",\"batch_rs\":" << (g_batchRs ? 1 : 0)
              << ",\"schema\":" << jsonQuote(backstoreSchemaModeName(g_schemaMode))
              << ",\"home_controller\":"
              << jsonQuote(g_homeControllerMode == HomeControllerMode::Ubcc ? "ubcc" : "ha-vi")
              << ",\"dram_delay_ps\":" << g_dramDelayPs
              << ",\"dsm_data_delay_ps\":" << g_dsmDataDelayPs
              << ",\"evidence_events\":" << (g_evidenceEvents ? 1 : 0)
              << ",\"fault_rule_args\":" << faultRuleArgs.size()
              << ",\"blc_bytes\":" << g_rdcfg.blc_bytes
              << ",\"desc_scratch_bytes\":" << g_rdcfg.desc_scratch_bytes
              << ",\"metadata_dram_bytes\":" << g_metadataDramTotalBytes
              << ",\"env\":{\"EP_SYNC_INTERVAL_PS\":"
              << jsonQuote(envOrEmpty("EP_SYNC_INTERVAL_PS"))
              << ",\"EP_LINK_LATENCY_PS\":"
              << jsonQuote(envOrEmpty("EP_LINK_LATENCY_PS"))
              << ",\"EP_PORT_HWM\":" << jsonQuote(envOrEmpty("EP_PORT_HWM"))
              << ",\"EP_NSIM_MAX_PENDING\":"
              << jsonQuote(envOrEmpty("EP_NSIM_MAX_PENDING")) << "}}"
              << std::endl;

    // Socket-plane model: this ubio process is the home directory + router for
    // exactly one (node, socket) plane. num_sockets from --num-sockets arg.
    int gid = static_cast<int>(gidOf(nid, sid));

    LogInfo("UBIO", "[UBIO-START] node={} socket={} gid={} creating ports...",
            nid, sid, gid);
    LogInfo("UBIO", "[RU-MANIFEST] node={} socket={} requested_rucomb={} effective_rucomb={} wire_version={} split_capability=1 active_retry_budget=8 recovery_query_ticks=1000000000 txn_abort=RECOVERY_BLOCKED",
        nid,sid,std::getenv("UBCC_RU_COMBINE") ? std::getenv("UBCC_RU_COMBINE") : "unset",
        std::getenv("UBCC_RU_COMBINE") && std::string(std::getenv("UBCC_RU_COMBINE"))=="1", cc::ru::WireVersion);
    PortConfig gem5Config;
    gem5Config.selfRole = "ubio";
    gem5Config.peerRole = "gem5";
    gem5Config.channelName = "coherence";
    gem5Config.nodeId = nid;
    gem5Config.socketId = sid;
    gem5Config.numNodes = g_numNodes;
    gem5Config.numSockets = g_numSockets;
    PortConfig netConfig;
    netConfig.selfRole = "ubio";
    netConfig.peerRole = "networksim";
    netConfig.channelName = "network";
    netConfig.nodeId = nid;
    netConfig.socketId = sid;
    netConfig.numNodes = g_numNodes;
    netConfig.numSockets = g_numSockets;
    Port *gem5Port = CreatePort(gem5Config);
    Port *netPort = CreatePort(netConfig);
    if (!gem5Port || !netPort) {
        LogError("UBIO", "[ubio:{}] port init failed", nid);
        if (gem5Port) DestroyPort(gem5Port);
        if (netPort) DestroyPort(netPort);
        return 1;
    }
    LogInfo("UBIO",
                 "[UBIO-IPC] nid={} sid={} coherence=ubio/gem5 network=ubio/networksim",
                 nid, sid);

    uint64_t tick = 0;
    cc::setUbioTickSource(&tick);

    std::unique_ptr<UBCCController> ubcc;
    if (g_homeControllerMode == HomeControllerMode::Ubcc) {
        ubcc.reset(new UBCCController(nid, sid, nullptr, 64,
                                      g_rdcfg.bloom_bytes, 0, g_numSockets,
                                      g_numNodes, &g_rdcfg));
        ubcc->setBatchRsEnabled(g_batchRs);
        ubcc->setResidentOverflowPolicy(g_overflowPolicy);
        if (ubccDebugClear) ubcc->setDebugClearTrace(true);
        ubcc->setVerboseLog(g_debugUbioPerf);
        ubcc->setEvidenceEvents(g_evidenceEvents);
    }
    // Phase 3: H64 mode disables Bloom-negative shortcut
    if (ubcc && g_schemaMode == BackstoreSchemaMode::H64) {
        ubcc->setH64BloomAllMisses(true);
    }

    // Phase 3: Build H64HostConfig if schema is H64 (production default)
    bool useH64 = (g_schemaMode == BackstoreSchemaMode::H64);
    cc::glob::H64HostConfig h64cfg;
    if (useH64) {
        // Logical metadata sizing: total 64B lines available in metadata DRAM.
        // Control records occupy offsets 0..num_groups-1; table data starts at num_groups.
        uint64_t perSocketLines = (g_metadataDramTotalBytes / ((uint64_t)g_numSockets)) / 64ULL;
        h64cfg.num_groups = 256;
        h64cfg.buckets_per_group = (perSocketLines >= h64cfg.num_groups)
            ? (perSocketLines - h64cfg.num_groups) / h64cfg.num_groups : 1;
        if (h64cfg.buckets_per_group < 1) h64cfg.buckets_per_group = 1;
        if (h64cfg.buckets_per_group > 16384) h64cfg.buckets_per_group = 16384;
        h64cfg.metadata_socket_lines = perSocketLines;
        h64cfg.hash_seed = 0x9e3779b97f4a7c15ULL;
        h64cfg.max_active_rmw = 8;
        h64cfg.max_pending_ops = 128;
        h64cfg.max_waiters_per_bucket = 8;
    }

    std::unique_ptr<UbioBackstoreHost> host;
    std::unique_ptr<HomeVIHost> haHost;
    std::unique_ptr<cc::ha::HAController> haController;
    std::unique_ptr<HomeVIAdapter> haAdapter;
    if (g_homeControllerMode == HomeControllerMode::Ubcc) {
        host.reset(new UbioBackstoreHost(*ubcc, gem5Port, netPort, nid, sid, tick,
                                        useH64, useH64 ? &h64cfg : nullptr));
    } else {
        if (g_haExactBase == 0) {
            const uint64_t kSegSize = cc::config::dsmSegmentBytes();
            g_haExactBase = (static_cast<uint64_t>(nid) << 40) + 2 * kSegSize
                + static_cast<uint64_t>(nid * g_numSockets + sid) * kSegSize;
        }
        cc::ha::HAController::Config config;
        config.directory = {
            g_haExactBase, g_haExactBytes, 64,
            static_cast<uint32_t>(g_numNodes)};
        config.perAddressQueueDepth = g_haQueueDepth;
        haController.reset(new cc::ha::HAController(config));
        haHost.reset(new HomeVIHost(gem5Port, netPort, nid, sid, tick));
        haHost->dsmData._dsmDramDelayPs = g_dsmDataDelayPs;
        haAdapter.reset(new HomeVIAdapter(*haController, *haHost, nid, sid, tick,
                                         g_haMaxActive));
    }
    // T_ubio_dram: argv --dram-delay-ps= has priority (no env fallback)
    if (host) {
        host->_ubioDramDelayPs = g_dramDelayPs;
        host->dsmData._dsmDramDelayPs = g_dsmDataDelayPs;
        ubcc->setHost(host.get());
        ubcc->setOutbound(host.get());
    }

    // ── Phase 3: Startup manifest & diagnostics ──────────────────────
    {
        LogInfo("UBIO", "[PAIR-REVISION] revision=invalidateonly-persist-before-comp-20260910 "
                "node={} socket={} invalidate_ack_requires_chi_barrier=1", nid, sid);
        if (g_homeControllerMode == HomeControllerMode::HaVi) {
            const auto &directory = haController->directory();
            LogInfo("UBIO",
                "[UBIO-HA-MANIFEST] controller=ha-vi node={} socket={} exact_base=0x{:x} "
                "exact_bytes={} line_bytes={} nodes={} line_count={} payload_bits={} "
                "payload_bytes_exact={} payload_bytes_allocated={} budget_bytes={} "
                "max_active={} per_address_queue={} resident_dir_bytes=0 h64_bytes=0",
                nid, sid, directory.config().base, directory.config().bytes,
                directory.config().lineBytes, directory.config().nodeCount,
                directory.lineCount(), directory.payloadBits(),
                directory.exactPayloadBytes(), directory.payloadBytes(),
                cc::ha::FlatBitmapDirectory::MaxPayloadBytes,
                g_haMaxActive, g_haQueueDepth);
        } else {
        const auto &layout = ubcc->directory().layout();
        constexpr size_t groupIndexStorage = ResidentDir::BloomGroups
                                             * sizeof(GroupIndex);
        // Phase 3: When H64 is active, the Host _groupIdx[16] (4 KiB) is
        // eliminated; no legacy host page-directory tracking.
        size_t hostLegacyGroupIndexDupe =
            (g_schemaMode == BackstoreSchemaMode::LegacySchemaA)
                ? groupIndexStorage : 0;
        const size_t dir_bytes   = layout.dir_bytes;
        const size_t bloom_bytes = g_rdcfg.bloom_bytes;
        const size_t blc_reserved= g_rdcfg.blc_bytes;
        const size_t desc_reserved=g_rdcfg.desc_scratch_bytes;
        const size_t total_on_chip = dir_bytes + bloom_bytes
                                     + groupIndexStorage
                                     + hostLegacyGroupIndexDupe
                                     + blc_reserved + desc_reserved;
        const size_t per_socket_dram = g_metadataDramTotalBytes
                                       / ((size_t)g_numSockets);
        const size_t capacity = layout.capacity;
        LogInfo("UBIO",
            "[UBIO-MANIFEST] node={} socket={} num_nodes={} num_sockets={}\n"
            "[UBIO-MANIFEST] resident_pa_bits={} resident_sharers_bits={}\n"
            "[UBIO-MANIFEST] schema_mode={} overflow_policy={}\n"
            "[UBIO-MANIFEST] metadata_dram_configured={} MiB per_socket={} MiB "
                "(authoritative range: see [EPBACKEND-MANIFEST])\n"
            "[UBIO-MANIFEST] resident_capacity={} entries ({}-way x {}-set)\n"
            "[UBIO-MANIFEST] on_chip_budget_total={} KiB (limit=512 KiB) "
                "experimental_oversized={}\n"
            "[UBIO-MANIFEST] on_chip_breakdown: dir={} KiB bloom={} KiB "
                "residentGroupIndex={} KiB hostLegacyGroupIndex={} KiB "
                "blc_reserved={} KiB desc_reserved={} KiB",
            nid, sid, g_numNodes, g_numSockets,
            layout.pa_bits, layout.sharers_bits,
            backstoreSchemaModeName(g_schemaMode),
            g_overflowPolicy == ResidentOverflowPolicy::Spill ? "spill" : "naive",
            g_metadataDramTotalBytes / (1024 * 1024),
            per_socket_dram / (1024 * 1024),
            capacity, layout.ways, layout.num_sets,
            total_on_chip / 1024,
            g_rdcfg.allow_oversized_for_test ? 1 : 0,
            dir_bytes / 1024, bloom_bytes / 1024,
            groupIndexStorage / 1024,
            hostLegacyGroupIndexDupe / 1024,
            blc_reserved / 1024, desc_reserved / 1024);

        // Phase 3: H64 active status
        if (g_schemaMode == BackstoreSchemaMode::H64) {
            LogInfo("UBIO",
                "[UBIO-MANIFEST] H64_ACTIVE: bounded_txn_max={} active_rmw_max={} "
                "num_groups={} buckets_per_group={} "
                "metadata_lines={} table_start_offset={} "
                "(logical offsets only, clean [DEBUG-H64-*] gating)",
                h64cfg.max_pending_ops, h64cfg.max_active_rmw,
                h64cfg.num_groups, h64cfg.buckets_per_group,
                h64cfg.metadata_socket_lines, h64cfg.tableDataStartOffset());
        } else if (g_schemaMode == BackstoreSchemaMode::LegacySchemaA) {
            LogInfo("UBIO",
                "[UBIO-MANIFEST] H64_INACTIVE: using legacy_schema_a "
                "(page-chain with unbounded page cache)");
        }

        // Hard budget assertion (includes host duplicate)
        if (total_on_chip > 512 * 1024 &&
            !g_rdcfg.allow_oversized_for_test) {
            LogError("UBIO",
                "[UBIO-FATAL] total on-chip budget {} KiB exceeds 512 KiB "
                "limit. Reduce bloom/blc/desc or increase sram.",
                total_on_chip / 1024);
            std::exit(1);
        }
        }
    }
    // ── End Phase 0 manifest ─────────────────────────────────────────

    bool gem5Done = false, netDone = false, peerExitFailed = false;
    bool peerExitStarted = false;
    bool peerExitComplete = false;
    bool networkExitStarted = false;
    uint64_t networkExitAttempts = 0;
    uint64_t networkExitLastSendMs = 0;
    bool peerExitQuiesceLogged = false;
    std::set<ubiocc::PeerExitCoordinator::PeerId> peerExitMarked;
    using SteadyClock = std::chrono::steady_clock;
    const auto peerExitClockOrigin = SteadyClock::now();
    const uint64_t localPeerExitId = peerExitNonce(nid, sid);
    const uint64_t peerExitRetryMs = peerExitIntervalFromEnv(
        "UBIO_PEER_EXIT_RETRY_MS", 100, 1, 5000);
    const uint64_t peerExitQuiesceMs = peerExitIntervalFromEnv(
        "UBIO_PEER_EXIT_QUIESCE_MS", 2000, 1, 10000);
    const uint64_t peerExitDeliveryBudgetMs = peerExitIntervalFromEnv(
        "UBIO_PEER_EXIT_DELIVERY_BUDGET_MS", 1000, 1, 5000);
    if (peerExitRetryMs > std::numeric_limits<uint64_t>::max() -
            peerExitDeliveryBudgetMs ||
        peerExitQuiesceMs <= peerExitRetryMs + peerExitDeliveryBudgetMs) {
        LogError("UBIO", "[UBIO-FATAL] PeerExit quiesceMs={} must exceed "
                 "retryMs={} + deliveryBudgetMs={}", peerExitQuiesceMs,
                 peerExitRetryMs, peerExitDeliveryBudgetMs);
        return 1;
    }
    auto peerExitNowMs = [&]() -> uint64_t {
        return static_cast<uint64_t>(std::chrono::duration_cast<
            std::chrono::milliseconds>(SteadyClock::now() - peerExitClockOrigin)
                                         .count());
    };
    ubiocc::PeerExitCoordinator peerExitCoordinator(
        static_cast<uint32_t>(g_numNodes), static_cast<uint32_t>(g_numSockets),
        {static_cast<uint32_t>(nid), static_cast<uint32_t>(sid)},
        {peerExitRetryMs, peerExitQuiesceMs},
        [&]() {
            LogInfo("UBIO", "[PEER-EXIT-CLOSE] local={}:{} exitId={}",
                    nid, sid, localPeerExitId);
            peerExitComplete = true;
        }, localPeerExitId);
    std::map<std::tuple<ubiocc::PeerExitCoordinator::PeerId, bool, uint64_t>,
             uint64_t>
        peerExitSendAttempts;
    auto sendPeerExitActions =
        [&](const std::vector<ubiocc::PeerExitCoordinator::Action> &actions) {
            for (const auto &action : actions) {
                if (!netPort || netDone)
                    continue;
                const bool isAck = action.kind ==
                    ubiocc::PeerExitCoordinator::ActionKind::Ack;
                auto attemptKey =
                    std::make_tuple(action.peer, isAck, action.exitId);
                const uint64_t attempt = ++peerExitSendAttempts[attemptKey];
                CoherenceMessage exit;
                exit.h.type = CoherenceMessageType::PeerExit;
                exit.h.srcNode = static_cast<uint16_t>(nid);
                exit.h.srcSocket = static_cast<uint16_t>(sid);
                exit.h.dstNode = static_cast<uint16_t>(action.peer.node);
                exit.h.dstSocket = static_cast<uint16_t>(action.peer.socket);
                exit.h.reqId = action.exitId;
                exit.h.seqNum = 1;
                if (isAck)
                    exit.h.flags |= static_cast<uint32_t>(CFLAG_PEER_EXIT_ACK);
                if (logPeerExitAttempt(attempt)) {
                    LogInfo("UBIO", "[PEER-EXIT-{}-SEND] local={}:{} peer={}:{} "
                            "exitId={} attempt={} version={}",
                            isAck ? "ACK" : "NOTIFY", nid, sid,
                            action.peer.node, action.peer.socket, action.exitId,
                            attempt, exit.h.seqNum);
                }
                const bool sent = sendCoh(
                    netPort, tick,
                    gidOf(nid, sid),
                    gidOf(action.peer.node, action.peer.socket), exit, true);
                if (!sent && logPeerExitAttempt(attempt)) {
                    LogWarn("UBIO", "[PEER-EXIT-{}-SEND-FAILED] local={}:{} "
                            "peer={}:{} exitId={} attempt={} "
                            "recovery=sender_notify_retry",
                            isAck ? "ACK" : "NOTIFY", nid, sid,
                            action.peer.node, action.peer.socket, action.exitId,
                            attempt);
                }
            }
        };
    auto logPeerExitQuiesce = [&]() {
        if (!peerExitQuiesceLogged && peerExitCoordinator.state() ==
                ubiocc::PeerExitCoordinator::State::Quiescing) {
            peerExitQuiesceLogged = true;
            LogInfo("UBIO", "[PEER-EXIT-QUIESCE] local={}:{} exitId={} "
                    "acked={}/{}",
                    nid, sid, peerExitCoordinator.exitId(),
                    peerExitCoordinator.ackedPeers().size(),
                    peerExitCoordinator.requiredPeers().size());
        }
    };
    auto sendNetworkExitRequest = [&]() {
        CoherenceMessage request;
        request.h.type = CoherenceMessageType::NetworkExit;
        request.h.srcNode = static_cast<uint16_t>(nid);
        request.h.srcSocket = static_cast<uint16_t>(sid);
        request.h.dstNode = static_cast<uint16_t>(nid);
        request.h.dstSocket = static_cast<uint16_t>(sid);
        request.h.reqId = localPeerExitId;
        request.h.seqNum = 1;
        const uint32_t localModule = gidOf(nid, sid);
        const bool sent = sendCoh(
            netPort, tick, localModule, localModule, request, true);
        ++networkExitAttempts;
        if (logPeerExitAttempt(networkExitAttempts)) {
            LogInfo("UBIO", "[NETWORK-EXIT-REQUEST-SEND] local={}:{} "
                    "exitId={} attempt={} sent={}", nid, sid,
                    localPeerExitId, networkExitAttempts, sent ? 1 : 0);
        }
        networkExitLastSendMs = peerExitNowMs();
    };
    struct ReliableResponse {
        CoherenceMessage message;
        uint32_t targetGid = 0;
        uint64_t attempts = 0;
    };
    static constexpr size_t kMaxReliableResponses = 8192;
    std::deque<ReliableResponse> reliableResponses;
    auto sendNetworkResponse = [&](const CoherenceMessage &response,
                                   uint32_t targetGid) {
        if (!reliableResponses.empty()) {
            panic_if(reliableResponses.size() >= kMaxReliableResponses,
                     "reliable response queue full type={} reqId={}",
                     coherenceMsgTypeName(response.h.type), response.h.reqId);
            reliableResponses.push_back({response, targetGid, 0});
            return;
        }
        if (sendCoh(netPort, tick, gidOf(nid, sid), targetGid,
                    response, true)) {
            return;
        }
        panic_if(reliableResponses.size() >= kMaxReliableResponses,
                 "reliable response queue full type={} reqId={}",
                 coherenceMsgTypeName(response.h.type), response.h.reqId);
        reliableResponses.push_back({response, targetGid, 1});
        LogWarn("UBIO", "[UBIO-RESP-QUEUED] local={}:{} type={} reqId={} "
                "target={} depth={} reason=send_failed", nid, sid,
                coherenceMsgTypeName(response.h.type), response.h.reqId,
                targetGid, reliableResponses.size());
    };
    auto drainReliableResponses = [&]() {
        while (!reliableResponses.empty()) {
            ReliableResponse &pending = reliableResponses.front();
            ++pending.attempts;
            if (!sendCoh(netPort, tick, gidOf(nid, sid), pending.targetGid,
                         pending.message, true)) {
                if (logPeerExitAttempt(pending.attempts)) {
                    LogWarn("UBIO", "[UBIO-RESP-RETRY] local={}:{} type={} "
                            "reqId={} target={} attempt={} depth={}", nid, sid,
                            coherenceMsgTypeName(pending.message.h.type),
                            pending.message.h.reqId, pending.targetGid,
                            pending.attempts, reliableResponses.size());
                }
                break;
            }
            LogInfo("UBIO", "[UBIO-RESP-SENT] local={}:{} type={} reqId={} "
                    "target={} attempts={} remaining={}", nid, sid,
                    coherenceMsgTypeName(pending.message.h.type),
                    pending.message.h.reqId, pending.targetGid,
                    pending.attempts, reliableResponses.size() - 1);
            reliableResponses.pop_front();
        }
    };
    bool barrierSnapshotWritten=false;
    auto writeSnapshot=[&](bool final) {
        cc::snapshot::Writer w("host",nid,sid,final);if(!w)return;
        w.metadata(tick);
        using cc::snapshot::field;
        auto msg=[&](const CoherenceMessage &m){w.row("{\"owner\":\"UbioHost\",\"phase\":\"pending\","+field("pa",m.h.homeLinePa)+","+field("reqId",m.h.reqId)+","+field("home",m.h.homeNode)+","+field("requester",m.h.requesterNode)+","+field("kind",unsigned(m.h.type))+"}");};
        if(host) {
            w.collection("pendingFills",host->_pendingFills,256,[&](const auto &x){w.row("{"+field("pa",x.pa)+","+field("fireTick",x.fireTick)+",\"kind\":\"backstoreFill\",\"unavailable_reason\":\"fill callback stores PA, not wire identity\"}");});
            w.collection("pendingBackstoreAcks",host->_pendingBackstoreAcks,256,[&](const auto &x){w.row("{"+field("pa",x.pa)+","+field("epoch",x.snapshotEpoch)+","+field("fireTick",x.fireTick)+",\"unavailable_reason\":\"backstore callback has no requester identity\"}");});
            std::vector<CoherenceMessage> grantReads;
            for(const auto &x:host->pendingGrantReads)if(x.active)grantReads.push_back(x.push);
            w.collection("pendingGrantReads",grantReads,32,msg);
            w.collection("H64DeferredReadsByPage",host->_deferredReadsByPage,256,[&](const auto &x){w.row("{"+field("page",x.first)+","+field("count",x.second.size())+",\"unavailable_reason\":\"page grouped deferred reads\"}");});
            auto metaIds=[&](const char *name,const auto &table){w.collection(name,table,256,[&](const auto &x){w.row("{"+field("reqId",x.first)+",\"unavailable_reason\":\"MetaRNF callback identity, not outer demand\"}");});};
            metaIds("metaPendingReads",host->_metaRNF._pendingReads);
            metaIds("metaPendingWrites",host->_metaRNF._pendingWrites);
            metaIds("metaPendingLineReads",host->_metaRNF._pendingLineReads);
            metaIds("metaPendingLineWrites",host->_metaRNF._pendingLineWrites);
            cc::snapshot::Writer mw("metarnf",nid,sid,final);mw.metadata(tick);
            for(int i=0;i<host->_metaRNF._deferredCount;++i){const auto &p=host->_metaRNF._deferredOps[i];mw.row("{\"owner\":\"MetaRNF\",\"phase\":\"DEFERRED\","+field("type",p.isWrite)+","+field("reqId",p.reqId)+","+field("bucketOffset",p.bucketOffset)+",\"unavailable_reason\":\"descriptor stores logical bucket offset, PA translated at send\"}");}
            mw.row("{\"collection\":\"deferred\","+field("total",host->_metaRNF._deferredCount)+","+field("emitted",host->_metaRNF._deferredCount)+",\"truncated\":0}");
            cc::snapshot::Writer hw("h64",nid,sid,final);hw.metadata(tick);
            if(host->_h64Host)hw.row(host->_h64Host->snapshotPending());
            else hw.row("{\"active\":false,\"unavailable_reason\":\"H64 host not configured\"}");
            w.collection("pendingDataRequests",host->pendingDataRequests,256,[&](const auto &x){msg(x.second);});
            w.collection("ruAfterWaiters",host->ruAfterWaiters,256,[&](const auto &x){msg(x.second);});
            w.collection("pendingDataWrites",host->pendingDataWrites,256,[&](const auto &x){w.row("{"+field("pa",x.first)+","+field("count",x.second.size())+"}");});
            w.row("{\"kind\":\"counts\","+field("pendingDataTxns",host->pendingDataTxns.size())+","+field("pendingDataResponses",host->pendingDataResponses.size())+","+field("dsmPending",host->dsmData.pendingCount)+"}");
        }
        w.collection("reliableResponses",reliableResponses,512,[&](const auto &x){msg(x.message);});
        cc::snapshot::Writer h("ha",nid,sid,final);h.metadata(tick);
        if(!haAdapter) {
            h.row("{\"profile\":\"ubcc\",\"active\":false,\"unavailable_reason\":\"HA adapter not instantiated in this profile\"}");
            for(const char *name:{"requests","writebacks","pendingHAOutputs","pendingDsmRetries","pendingTokenRevokes","expectedResponses","wireRequests"})
                h.row(std::string("{\"collection\":\"")+name+"\",\"total\":0,\"emitted\":0,\"truncated\":0}");
        } else {
            haAdapter->snapshotPending(h);
        }
    };

    using BarrierKey = std::pair<uint32_t, uint32_t>;
    constexpr uint32_t startupTag = 0x80000000u;
    // Bit30 namespaces the two-phase drain rendezvous. It is not a plane and
    // must be excluded everywhere a barrier mask is decoded.
    constexpr uint32_t drainTag = 0x40000000u;
    std::map<std::pair<uint32_t, uint32_t>, bool> drainBeginSent;
    bool startupPending = false;
    bool startupSeen = false;
    uint32_t startupMask = 0, startupSeq = 0;
    uint64_t startupStartMs = 0;
    auto bloomValidMask = [&]() {
        uint32_t mask = 0;
        if (ubcc) {
            for (int slice = 0; slice < ResidentDir::BloomGroups; ++slice) {
                if (ubcc->directory().bloomSliceControl(slice).state ==
                        ResidentDir::BloomSliceState::Valid &&
                    !ubcc->directory().bloomSliceControl(slice).retryRequired)
                    mask |= 1U << slice;
            }
        }
        return mask;
    };
    auto needsBloomReady = [&]() {
        return ubcc && ubcc->h64BloomAllMisses() &&
            ubcc->directory().bloomSliceBytes() != 0 &&
            ubcc->residentOverflowPolicy() != ResidentOverflowPolicy::NaiveEvict;
    };
    LogInfo("UBIO", "[BLOOM-READY-CONFIG] home={}:{} enabled={} required={} timeout_ms={}",
            nid, sid, waitBloomReady, needsBloomReady(), startupBudgetMs);
    static constexpr size_t kMaxBarrierPlanes = 32;
    static constexpr size_t kMaxQueuedBarrierGenerations = 4;
    struct BarrierArrivals {
        std::array<std::array<uint32_t, kMaxQueuedBarrierGenerations>,
                   kMaxBarrierPlanes> seqs{};
        std::array<uint8_t, kMaxBarrierPlanes> head{};
        std::array<uint8_t, kMaxBarrierPlanes> count{};
    };
    std::map<BarrierKey, BarrierArrivals> barrierArrivals;
    auto barrierReady = [&](const BarrierKey &bk, const BarrierArrivals &arrivals) {
        for (size_t plane = 0; plane < kMaxBarrierPlanes; ++plane) {
            if (((bk.first & ~(startupTag | drainTag)) & (1U << plane)) == 0)
                continue;
            if (arrivals.count[plane] == 0)
                return false;
        }
        return true;
    };
    auto releaseBarrier = [&](const BarrierKey &bk) {
        auto it = barrierArrivals.find(bk);
        if (it == barrierArrivals.end() || !barrierReady(bk, it->second))
            return;

        for (int targetPlane = 0; targetPlane < static_cast<int>(kMaxBarrierPlanes); ++targetPlane) {
            if (((bk.first & ~(startupTag | drainTag)) & (1U << targetPlane)) == 0)
                continue;
            const int targetNode = targetPlane / g_numSockets;
            if (targetNode >= 32)
                continue;
            const size_t plane = static_cast<size_t>(targetPlane);
            const uint32_t seq = it->second.seqs[plane][it->second.head[plane]];
            const int targetSocket = targetPlane % g_numSockets;
            Port *deliveryPort = (targetNode == nid && targetSocket == sid)
                ? gem5Port : netPort;
            Message *rel = AllocateSendMessage(deliveryPort, tick);
            panic_if(!rel, "barrier release allocation failed mask=0x{:x} plane={}",
                     bk.first, targetPlane);
            SetMessageSourceId(rel, gidOf(nid, sid));
            SetMessageTargetId(rel, gidOf(targetNode, targetSocket));
            CoherenceMessage rmsg;
            rmsg.h.type = CoherenceMessageType::BarrierRelease;
            rmsg.b.barrier.mask = bk.first;
            // Each isolated gem5 process may have an independently observed
            // generation; release exactly the generation it reported.
            rmsg.b.barrier.seq = seq;
            if (bk.first & startupTag)
                LogInfo("UBIO", "[STARTUP-READY-RELEASE] home={}:{} target={} mask=0x{:x} seq={} tick={}",
                        nid, sid, targetPlane, bk.first, seq, tick);
            panic_if(sizeof(rmsg) > GetMaxPayloadSize(),
                     "barrier release payload too large mask=0x{:x} plane={}",
                     bk.first, targetPlane);
            SetMessagePayload(rel, &rmsg, sizeof(rmsg));
            if (g_debugUbioPerf) {
                LogDebug("UBIO",
                    "[DEBUG-UBIO-BARRIER] release mask=0x{:x} plane={} seq={} route={} tick={}",
                    bk.first, targetPlane, seq,
                    deliveryPort == gem5Port ? "gem5" : "net", tick);
            }
            panic_if(!SendMessage(deliveryPort, rel),
                     "barrier release send failed mask=0x{:x} plane={}",
                     bk.first, targetPlane);
        }
        bool empty = true;
        for (size_t plane = 0; plane < kMaxBarrierPlanes; ++plane) {
            if (((bk.first & ~(startupTag | drainTag)) & (1U << plane)) == 0)
                continue;
            it->second.head[plane] = static_cast<uint8_t>(
                (it->second.head[plane] + 1) % kMaxQueuedBarrierGenerations);
            --it->second.count[plane];
            empty = empty && it->second.count[plane] == 0;
        }
        if (empty) {
            barrierArrivals.erase(it);
            if (bk.first & drainTag)
                drainBeginSent.erase({bk.first, 0});
        }
    };

    // Shared admission path for ordinary arrivals and the one deferred local
    // startup arrival. Never retain a transport-owned Message pointer.
    auto admitBarrier = [&](uint32_t mask, uint32_t seq, int src, bool fromNetwork) {
        const uint32_t planes = mask & ~(startupTag | drainTag);
        const bool badSource = src < 0 || src >= 31 || !(planes & (1U << src));
        if (seq <= 1 || badSource || !planes)
            LogInfo("UBIO", "[BARRIER-ADMIT] node={} socket={} num_sockets={} src_gid={} src_node={} "
                "src_socket={} wire_plane_mask=0x{:x} planes=0x{:x} seq={} leader_plane={} from_network={}",
                nid,sid,g_numSockets,src,src/g_numSockets,src%g_numSockets,mask,planes,seq,
                planes ? __builtin_ctz(planes) : -1,fromNetwork);
        panic_if(planes == 0, "barrier mask must not be empty");
        if (!fromNetwork && (mask & (startupTag | drainTag)) == 0 &&
            !barrierSnapshotWritten) {
            writeSnapshot(false);
            barrierSnapshotWritten = true;
        }
        const int leaderPlane = __builtin_ctz(planes);
        const int leaderNode = leaderPlane / g_numSockets;
        const int leaderSocket = leaderPlane % g_numSockets;
        if (nid == leaderNode && sid == leaderSocket) {
            panic_if(src < 0 || src >= 31 || (planes & (1U << src)) == 0,
                     "invalid barrier source={} mask=0x{:x}", src, mask);
            BarrierKey bk{mask, 0};
            BarrierArrivals &arrivals = barrierArrivals[bk];
            const size_t plane = static_cast<size_t>(src);
            panic_if(arrivals.count[plane] == kMaxQueuedBarrierGenerations,
                     "barrier FIFO full mask=0x{:x} plane={}", mask, src);
            const size_t tail = (arrivals.head[plane] + arrivals.count[plane]) %
                                kMaxQueuedBarrierGenerations;
            arrivals.seqs[plane][tail] = seq;
            ++arrivals.count[plane];
            if ((mask & drainTag) && !barrierReady(bk, arrivals)) {
                // The first drain arrival (the node that observed the guest
                // drain control) tells the leader to start the second phase:
                // every other node must perform its own local drain and then
                // report the same drain generation. One DrainBegin per node's
                // socket0 is enough; the gem5 runner fans out its local
                // sockets after the local drain closes.
                auto key = std::make_pair(mask, seq);
                if (!drainBeginSent[key]) {
                    drainBeginSent[key] = true;
                    for (int targetNode = 0; targetNode < 32; ++targetNode) {
                        const int targetPlane = targetNode * g_numSockets;
                        if (targetPlane >= static_cast<int>(kMaxBarrierPlanes) ||
                            !(planes & (1U << targetPlane)))
                            continue;
                        if (targetNode == nid)
                            continue;  // initiator already drained
                        const int targetSocket = 0;
                        Port *dp = (targetNode == nid && targetSocket == sid)
                            ? gem5Port : netPort;
                        Message *dm = AllocateSendMessage(dp, tick);
                        panic_if(!dm, "drain begin allocation failed mask=0x{:x}", mask);
                        CoherenceMessage dmsg;
                        dmsg.h.type = CoherenceMessageType::DrainBegin;
                        dmsg.b.barrier.mask = mask;
                        dmsg.b.barrier.seq = seq;
                        SetMessagePayload(dm, &dmsg, sizeof(dmsg));
                        SetMessageSourceId(dm, gidOf(nid, sid));
                        SetMessageTargetId(dm, gidOf(targetNode, targetSocket));
                        LogInfo("UBIO", "[DRAIN-BEGIN-SEND] home={}:{} target={} mask=0x{:x} seq={} tick={}",
                                nid, sid, targetNode, mask, seq, tick);
                        panic_if(!SendMessage(dp, dm),
                                 "drain begin send failed mask=0x{:x} node={}", mask, targetNode);
                    }
                }
            }
            releaseBarrier(bk);
        } else if (!fromNetwork && netPort) {
            Message *fwd = AllocateSendMessage(netPort, tick);
            panic_if(!fwd, "barrier arrival allocation failed");
            CoherenceMessage msg;
            msg.h.type = CoherenceMessageType::BarrierReached;
            msg.b.barrier.mask = mask;
            msg.b.barrier.seq = seq;
            SetMessagePayload(fwd, &msg, sizeof(msg));
            SetMessageSourceId(fwd, gidOf(nid, sid));
            SetMessageTargetId(fwd, gidOf(leaderNode, leaderSocket));
            panic_if(!SendMessage(netPort, fwd), "barrier arrival send failed");
        }
    };

    auto pollAndProcess = [&](Port *port, Port *replyPort, bool fromNetwork, bool *doneFlag) {
        (void)replyPort;
        if (!port) return;
        ReceiveStatus st;
        const Message *m = ReceiveMessage(port, tick, &st);
        int drain_cnt = 0;
        while (m && st == ReceiveStatus::Message) {
            if (++drain_cnt > 200) break;  // prevent starvation of other ports
            if (GetMessageType(m) == MessageType::Terminate) {
                LogInfo("UBIO", "[ubio:{}] recv TERMINATE ts={} from_net={}",
                             nid, GetMessageTimestamp(m), fromNetwork);
                if (!fromNetwork) {
                    if (!gem5Done) {
                        if (ubcc) {
                        LogInfo("UBIO", "[UBCC-STATS-PHASE] gem5_terminated");
                        ubcc->directory().dumpStatsJson();
                        LogInfo("UBIO", "[UBCC-STATS] {}", ubcc->dumpStatsJson());
                        }
                    }
                    gem5Done = true;
                    *doneFlag = true;
                    if (!peerExitStarted) {
                        peerExitStarted = true;
                        const uint64_t nowMs = peerExitNowMs();
                        const auto actions =
                            peerExitCoordinator.startLocalExit(nowMs);
                        LogInfo("UBIO", "[PEER-EXIT-START] local={}:{} exitId={} "
                                "version=1 required={} seenNotify={} retryMs={} "
                                "quiesceMs={} deliveryBudgetMs={} "
                                "contract=bounded_transient_loss_delay",
                                nid, sid, peerExitCoordinator.exitId(),
                                peerExitCoordinator.requiredPeers().size(),
                                peerExitCoordinator.seenNotifyPeers().size(),
                                peerExitRetryMs, peerExitQuiesceMs,
                                peerExitDeliveryBudgetMs);
                        sendPeerExitActions(actions);
                        logPeerExitQuiesce();
                    }
                } else {
                    if (peerExitCoordinator.state() !=
                            ubiocc::PeerExitCoordinator::State::Closed) {
                        peerExitFailed = true;
                        LogError("UBIO", "[PEER-EXIT-WARN] local={}:{} "
                                 "network terminated before handshake state={}",
                                 nid, sid, static_cast<unsigned>(
                                     peerExitCoordinator.state()));
                    }
                    *doneFlag = true;
                }
                if (*doneFlag) break;
                m = ReceiveMessage(port, tick, &st);
                continue;
            }
            if (GetMessageType(m) == MessageType::ControlSync) {
                m = ReceiveMessage(port, tick, &st);
                continue;
            }
            if (GetMessageType(m) != MessageType::Payload) {
                LogWarn("UBIO", "[ubio:{}] drop Message type={} ts={} size={}",
                             nid, static_cast<unsigned>(GetMessageType(m)),
                             GetMessageTimestamp(m), GetMessagePayloadSize(m));
                m = ReceiveMessage(port, tick, &st);
                continue;
            }

            const CoherenceMessage *coh =
                GetMessagePayloadSize(m) == sizeof(CoherenceMessage)
                    ? static_cast<const CoherenceMessage *>(GetMessagePayloadData(m))
                    : nullptr;
            if (!coh) {
                LogWarn("UBIO", "[ubio:{}] bad payload size={} req_id={}",
                             nid, GetMessagePayloadSize(m), GetMessageRequestId(m));
                m = ReceiveMessage(port, tick, &st);
                continue;
            }
            if (coh->h.type == CoherenceMessageType::UpgradeReq ||
                coh->h.type == CoherenceMessageType::UpgradeResp) {
                LogInfo("UBIO", "[UPGRADE-FORENSIC] stage={} local={}:{} "
                        "pa=0x{:x} type={} reqId={} epoch={} src={}:{} dst={}:{} "
                        "envelope={}:{} msgTs={} tick={}",
                        fromNetwork ? "UBIO_NET_RECV" : "UBIO_GEM5_RECV",
                        nid, sid, coh->h.homeLinePa,
                        coherenceMsgTypeName(coh->h.type), coh->h.reqId,
                        coh->h.epoch, coh->h.srcNode, coh->h.srcSocket,
                        coh->h.dstNode, coh->h.dstSocket,
                        GetMessageSourceId(m), GetMessageTargetId(m),
                        GetMessageTimestamp(m), tick);
            }

            const bool homeRecovery = coh->h.type == CoherenceMessageType::OuterFenceReq ||
                coh->h.type == CoherenceMessageType::ClearReq ||
                coh->h.type == CoherenceMessageType::UpgradeDoneReq ||
                ((coh->h.type == CoherenceMessageType::AtomicAck ||
                  coh->h.type == CoherenceMessageType::HAPermissionAck) &&
                 !(coh->h.flags & CFLAG_ACCEPTED));
            if (gem5Done && !homeRecovery && coh->h.type != CoherenceMessageType::PeerExit &&
                coh->h.type != CoherenceMessageType::NetworkExit) {
                static uint64_t postExitDrops = 0;
                if (++postExitDrops <= 8 || logPeerExitAttempt(postExitDrops)) {
                    LogWarn("UBIO", "[POST-EXIT-DROP] local={}:{} type={} "
                            "src={}:{} reqId={} reason=local_cache_plane_exited",
                            nid, sid, coherenceMsgTypeName(coh->h.type),
                            coh->h.srcNode, coh->h.srcSocket, coh->h.reqId);
                }
                m = ReceiveMessage(port, tick, &st);
                continue;
            }

            // Two-phase drain: forward the leader's DrainBegin to this
            // node's gem5 process (socket0 adapter). The runner then performs
            // the local drain and reports every plane's arrival.
            if (coh->h.type == CoherenceMessageType::DrainBegin) {
                if (fromNetwork) {
                    Message *db = AllocateSendMessage(gem5Port, tick);
                    panic_if(!db, "drain begin forward allocation failed");
                    CopyMessage(db, m);
                    SetMessageSourceId(db, gidOf(nid, sid));
                    SetMessageTargetId(db, gidOf(nid, sid));
                    panic_if(!SendMessage(gem5Port, db),
                             "drain begin forward failed node={}", nid);
                    LogInfo("UBIO", "[DRAIN-BEGIN-FWD] local={}:{} mask=0x{:x} seq={} tick={}",
                            nid, sid, coh->b.barrier.mask, coh->b.barrier.seq, tick);
                }
                m = ReceiveMessage(port, tick, &st);
                continue;
            }

            // Forward BarrierRelease from network to local gem5 (per-socket barrier).
            if (coh->h.type == CoherenceMessageType::BarrierRelease) {
                if (fromNetwork) {
                    // Arrived from a peer ubio (another local socket) — forward
                    // to local gem5's UBAdapter via gem5Port.
                    Message *rel = AllocateSendMessage(gem5Port, tick);
                    if (rel) {
                        CopyMessage(rel, m);
                        SetMessageSourceId(rel, gidOf(nid, sid));
                        SetMessageTargetId(rel, gidOf(nid, sid));
                        SendMessage(gem5Port, rel);
                        if (g_debugUbioPerf)
                            LogDebug("UBIO", "[DEBUG-UBIO-BARRIER] n{} release fwd mask=0x{:x}",
                                         nid, coh->b.barrier.mask);
                    }
                }
                // Already handled via gem5Port send above; skip further processing.
                m = ReceiveMessage(port, tick, &st);
                continue;
            }

            // Cross-node barrier (now a PAYLOAD CoherenceMessage). Each set
                // mask bit identifies one
                // (node,socket) plane. Once all masked planes arrive, reply
                // BarrierRelease to those same planes.
                // TC90 fix: key by (mask, seq) to distinguish successive barriers
                // sharing the same mask. Without this, interleaved BarrierReached
                // messages from different generations pollute the set and get
                // cleared together, causing later barriers to never complete.
                if (coh->h.type == CoherenceMessageType::BarrierReached) {
                    uint32_t mask = coh->b.barrier.mask;
                    uint32_t seq  = coh->b.barrier.seq;
                    int src = static_cast<int>(GetMessageSourceId(m));
                    if (!fromNetwork && (mask & startupTag)) {
                        panic_if(startupSeen, "duplicate portable startup barrier");
                        startupSeen = startupPending = true;
                        startupMask = mask;
                        startupSeq = seq;
                        startupStartMs = peerExitNowMs();
                        LogInfo("UBIO", "[STARTUP-READY-WAIT] home={}:{} mask=0x{:x} seq={} valid=0x{:x} tick={}",
                                nid, sid, mask, seq, bloomValidMask(), tick);
                    } else {
                        admitBarrier(mask, seq, src, fromNetwork);
                    }
                m = ReceiveMessage(port, tick, &st);
                continue;
            }

            LogDebug("UBIO", "[ubio:{}] {} recv {} reqId={} src={} dst={}",
                         nid, fromNetwork ? "net" : "gem5",
                         coherenceMsgTypeName(coh->h.type), coh->h.reqId,
                         GetMessageSourceId(m), GetMessageTargetId(m));
            if (TracePerfPolicy::get().shouldEmit("ubio")) {
                LogInfo("UBIO", "[TRACE-PERF] {}|{}|ubio|{}|0x{:x}|{}|{}",
                             GetMessageTimestamp(m), nid, coh->h.reqId, coh->h.homeLinePa,
                             fromNetwork ? "RECV_NET" : "RECV_GEM5",
                             coherenceMsgTypeName(coh->h.type));
            }

            // Debug fault injection: evaluate rules against this message.
            // copies: 0 = drop (skip processing+forwarding), 1 = normal,
            // 2 = duplicate (process/forward twice). Only fire on the node the
            // message is destined for, matching the original UBIOModule's
            // per-node semantics.
            int faultCopies = 1;
            if ((!g_faultRules.empty() || !g_orderInjections.empty()) &&
                (int)coh->h.dstNode == nid) {
                faultCopies = applyUbioFault(*coh, nid, tick, fromNetwork);
                if (faultCopies == 0) {
                    // Dropped — neither processed nor forwarded.
                    m = ReceiveMessage(port, tick, &st);
                    continue;
                }
            }

            // PeerExit is deliberately processed only after fault injection so
            // drop/duplicate rules exercise the reliable wall-clock handshake.
            if (coh->h.type == CoherenceMessageType::PeerExit) {
                if (!fromNetwork) {
                    LogWarn("UBIO", "[PEER-EXIT-WARN] local={}:{} ignored "
                            "non-network PeerExit src={}:{} exitId={}",
                            nid, sid, coh->h.srcNode, coh->h.srcSocket,
                            coh->h.reqId);
                    m = ReceiveMessage(port, tick, &st);
                    continue;
                }
                constexpr uint32_t kPeerExitFlags =
                    static_cast<uint32_t>(CFLAG_PEER_EXIT_ACK);
                const uint32_t sourceModule = gidOf(
                    static_cast<int>(coh->h.srcNode),
                    static_cast<int>(coh->h.srcSocket));
                const uint32_t localModule = gidOf(nid, sid);
                if (coh->h.seqNum != 1 || coh->h.reqId == 0 ||
                    (coh->h.flags & ~kPeerExitFlags) != 0 ||
                    GetMessageRequestId(m) != coh->h.reqId ||
                    GetMessageSourceId(m) != sourceModule ||
                    GetMessageTargetId(m) != localModule) {
                    LogWarn("UBIO", "[PEER-EXIT-WARN] local={}:{} peer={}:{} "
                            "exitId={} version={} flags=0x{:x} envelope={}:{} "
                            "reqEnvelope={} ignored=invalid_protocol",
                            nid, sid, coh->h.srcNode, coh->h.srcSocket,
                            coh->h.reqId, coh->h.seqNum, coh->h.flags,
                            GetMessageSourceId(m), GetMessageTargetId(m),
                            GetMessageRequestId(m));
                    m = ReceiveMessage(port, tick, &st);
                    continue;
                }
                const bool isAck = (coh->h.flags &
                    static_cast<uint32_t>(CFLAG_PEER_EXIT_ACK)) != 0;
                const ubiocc::PeerExitCoordinator::PeerId peer{
                    coh->h.srcNode, coh->h.srcSocket};
                if (coh->h.dstNode != static_cast<uint16_t>(nid) ||
                    coh->h.dstSocket != static_cast<uint16_t>(sid) ||
                    peer.node >= static_cast<uint32_t>(g_numNodes) ||
                    peer.socket >= static_cast<uint32_t>(g_numSockets) ||
                    (peer.node == static_cast<uint32_t>(nid) &&
                     peer.socket == static_cast<uint32_t>(sid))) {
                    LogWarn("UBIO", "[PEER-EXIT-WARN] local={}:{} peer={}:{} "
                            "dst={}:{} exitId={} ignored=invalid_peer_or_route",
                            nid, sid, peer.node, peer.socket, coh->h.dstNode,
                            coh->h.dstSocket, coh->h.reqId);
                    m = ReceiveMessage(port, tick, &st);
                    continue;
                }
                for (int rep = 0; rep < faultCopies; ++rep) {
                    LogInfo("UBIO", "[PEER-EXIT-{}-RECV] local={}:{} peer={}:{} "
                            "exitId={} version={} copy={}/{}",
                            isAck ? "ACK" : "NOTIFY", nid, sid,
                            peer.node, peer.socket, coh->h.reqId, coh->h.seqNum,
                            rep + 1, faultCopies);
                    if (isAck) {
                        sendPeerExitActions(peerExitCoordinator.receiveAck(
                            peer, coh->h.reqId, peerExitNowMs()));
                    } else {
                        if (peerExitMarked.insert(peer).second) {
                            if (ubcc)
                                ubcc->markPeerPlaneExited(peer.node, peer.socket);
                            if (haAdapter)
                                haAdapter->handle(*coh);
                        }
                        sendPeerExitActions(peerExitCoordinator.receiveNotify(
                            peer, coh->h.reqId, peerExitNowMs()));
                    }
                    logPeerExitQuiesce();
                }
                m = ReceiveMessage(port, tick, &st);
                continue;
            }

            if (coh->h.type == CoherenceMessageType::NetworkExit) {
                const uint32_t localModule = gidOf(nid, sid);
                constexpr uint32_t kAckFlag =
                    static_cast<uint32_t>(CFLAG_NETWORK_EXIT_ACK);
                if (!fromNetwork || coh->h.seqNum != 1 ||
                    coh->h.reqId != localPeerExitId ||
                    coh->h.flags != kAckFlag ||
                    coh->h.srcNode != static_cast<uint16_t>(nid) ||
                    coh->h.srcSocket != static_cast<uint16_t>(sid) ||
                    coh->h.dstNode != static_cast<uint16_t>(nid) ||
                    coh->h.dstSocket != static_cast<uint16_t>(sid) ||
                    GetMessageRequestId(m) != localPeerExitId ||
                    GetMessageSourceId(m) != localModule ||
                    GetMessageTargetId(m) != localModule) {
                    LogWarn("UBIO", "[NETWORK-EXIT-WARN] local={}:{} exitId={} "
                            "ignored=invalid_ack", nid, sid, coh->h.reqId);
                    m = ReceiveMessage(port, tick, &st);
                    continue;
                }
                LogInfo("UBIO", "[NETWORK-EXIT-ACK-RECV] local={}:{} exitId={} "
                        "attempts={}", nid, sid, localPeerExitId,
                        networkExitAttempts);
                netDone = true;
                *doneFlag = true;
                break;
            }

            if (g_debugUbioPerf && (coh->h.type == CoherenceMessageType::ClearReq ||
                coh->h.type == CoherenceMessageType::ClearResp)) {
                LogDebug("UBIO",
                             "[DEBUG-UBIO-CLEAR] recv nid={} from={} type={} reqId={} pa=0x{:x} srcNode={} dstNode={} requester={} epoch={}",
                             nid, fromNetwork ? "net" : "gem5",
                             coherenceMsgTypeName(coh->h.type),
                             coh->h.reqId, coh->h.homeLinePa,
                             coh->h.srcNode, coh->h.dstNode,
                             coh->h.requesterNode, coh->h.epoch);
            }

            if (g_debugUbioPerf && (coh->h.type == CoherenceMessageType::RecallReq ||
                coh->h.type == CoherenceMessageType::RecallResp)) {
                LogDebug("UBIO", "[DEBUG-RECALL-TRACE-C] ubio:{} {} {} reqId={} cohDst={}",
                             nid, fromNetwork ? "net" : "gem5",
                             coherenceMsgTypeName(coh->h.type), coh->h.reqId, coh->h.dstNode);
            }

            if (g_debugUbioPerf && coh->h.type == CoherenceMessageType::ReadReq) {
                LogDebug("UBIO",
                             "[DEBUG-UBIO-RR-PATH] reqId={} from={} srcNode={} dstNode={} nid={} enter_dstNode_check={} homeLinePa=0x{:x}",
                             coh->h.reqId, fromNetwork ? "net" : "gem5",
                             coh->h.srcNode, coh->h.dstNode, nid,
                             (coh->h.dstNode != nid) ? "true" : "false",
                             coh->h.homeLinePa);
            }

            if (coh->h.dstNode != nid || coh->h.dstSocket != sid) {
                // If this PA belongs to our local DSM plane, force local processing
                bool isDsm = ubcc ? ubcc->isDsmAddr(coh->h.homeLinePa)
                                  : (haController &&
                                      haController->directory().contains(coh->h.homeLinePa));
                if (coh->h.type == CoherenceMessageType::OuterFenceReq ||
                    coh->h.type == CoherenceMessageType::OuterFenceResp) isDsm = false;
                if (g_debugUbioPerf && coh->h.type == CoherenceMessageType::ReadReq) {
                    LogDebug("UBIO",
                                 "[DEBUG-UBIO-RR-PATH] reqId={} dstNode!=nid true, isDsmAddr={} -> pass_non_dsm_check={} homeLinePa=0x{:x}",
                                 coh->h.reqId,
                                 isDsm ? "true" : "false",
                                 (!isDsm) ? "true" : "false",
                                 coh->h.homeLinePa);
                }
                if (!isDsm || !isUbccIngress(coh->h.type)) {
                    // Forward cross-node. The isDsm "force local" only applies to
                    // UBCC-ingress requests (ReadReq/Writeback/Upgrade/...) whose
                    // PA determines local ownership. Transit control messages
                    // (InvalidateReq/RecallReq/UpgradeAckNotify/...Resp — anything
                    // not isUbccIngress) are point-to-point: route by dstNode
                    // even if homeLinePa happens to fall in our DSM range.
                    // (Without this, an InvalidateReq from gem5 to a remote
                    // sharer was dropped as "unsupported local type" and the
                    // upgrade's invalidation acks never came back → deadlock.)
                    if (netPort) {
                        if (g_debugUbioPerf) {
                            LogDebug("UBIO", "[DEBUG-TRACE-2] n{} FWD {} dst={}:{} via net",
                                         nid, coherenceMsgTypeName(coh->h.type),
                                         coh->h.dstNode, coh->h.dstSocket);
                        }
                        bool sent = sendCoh(netPort, tick,
                                            gidOf(nid, sid),
                                            gidOf(coh->h.dstNode, coh->h.dstSocket),
                                            *coh, true);
                        if (g_debugUbioPerf && coh->h.type == CoherenceMessageType::ReadReq) {
                            LogDebug("UBIO",
                                         "[DEBUG-UBIO-RR-PATH] reqId={} forward_sendCoh_called=true sendCoh_ret={} dstNode={}",
                                         coh->h.reqId, sent ? "true" : "false", coh->h.dstNode);
                        }
                    } else {
                        if (g_debugUbioPerf) {
                            LogDebug("UBIO", "[ubio:{}] DROP cross-node {} (no net)",
                                         nid, coherenceMsgTypeName(coh->h.type));
                        }
                        if (g_debugUbioPerf && coh->h.type == CoherenceMessageType::ReadReq) {
                            LogDebug("UBIO",
                                         "[DEBUG-UBIO-RR-PATH] reqId={} forward_sendCoh_called=false reason=no_netPort",
                                         coh->h.reqId);
                        }
                    }
                    m = ReceiveMessage(port, tick, &st);
                    continue;
                }
            }

            if (fromNetwork) {
                for (int rep = 0; rep < faultCopies; ++rep) {
                    if (haAdapter) {
                        // Home-directed HA wire traffic (permission requests and
                        // acknowledgements, recall responses, invalidate acks,
                        // probes, writebacks, and evictions) terminates here.
                        if (haAdapter->handle(*coh)) continue;

                        // Point-to-point HA control traffic terminates in the
                        // local gem5 participant, not in the home controller.
                        if (isGem5Ingress(coh->h.type)) {
                            if (gem5Done) {
                                LogError("UBIO",
                                    "[UBIO-HA-FATAL] cannot deliver network {} to exited "
                                    "gem5 node={} socket={} reqId={} pa=0x{:x}",
                                    coherenceMsgTypeName(coh->h.type), nid, sid,
                                    coh->h.reqId, coh->h.homeLinePa);
                            } else {
                                panic_if(!sendCoh(gem5Port, tick,
                                                  gidOf(nid, sid), gidOf(nid, sid),
                                                  *coh),
                                    "HA network-to-gem5 send failed type={} reqId={}",
                                    coherenceMsgTypeName(coh->h.type), coh->h.reqId);
                            }
                            continue;
                        }

                        CoherenceMessage reject;
                        if (buildHaLegacyReject(*coh, nid, sid, reject)) {
                            LogError("UBIO",
                                "[UBIO-HA-REJECT] unsupported legacy network request "
                                "type={} reqId={} pa=0x{:x}",
                                coherenceMsgTypeName(coh->h.type), coh->h.reqId,
                                coh->h.homeLinePa);
                            panic_if(!sendCoh(netPort, tick, gidOf(nid, sid),
                                      gidOf(coh->h.srcNode, coh->h.srcSocket),
                                      reject, true),
                                "HA legacy reject send failed type={} reqId={}",
                                coherenceMsgTypeName(reject.h.type), reject.h.reqId);
                        } else {
                            LogError("UBIO",
                                "[UBIO-HA-FATAL] unsupported network message type={} "
                                "reqId={} pa=0x{:x}; no legacy UBCC/MetaRNF path exists",
                                coherenceMsgTypeName(coh->h.type), coh->h.reqId,
                                coh->h.homeLinePa);
                            panic_if(true,
                                "HA mode unsupported network message type={} reqId={} pa=0x{:x}",
                                coherenceMsgTypeName(coh->h.type), coh->h.reqId,
                                coh->h.homeLinePa);
                        }
                        continue;
                    }

                    panic_if(!ubcc || !host,
                             "UBCC network dispatch lacks controller/host type={} reqId={}",
                             coherenceMsgTypeName(coh->h.type), coh->h.reqId);
                    CoherenceMessage response;
                    bool hasResponse = false;
                    host->_metaRNF.enterReentrant();
                    bool handled = handleUbccMessage(*ubcc, *host, nid, sid, *coh, response, hasResponse);
                    if (hasResponse) ubcc->stampOuterResponse(response);
                    host->_metaRNF.leaveReentrant();
                    if (handled && coh->h.type == CoherenceMessageType::RecallResp) {
                        // RECALL.DONE only flips state inside the home UBCC; there is
                        // no normal response packet back to gem5. Mirror the RecallResp
                        // to the local UBAdapter as a wake-only notification so the
                        // requester's EP-SNF retries immediately instead of waiting for
                        // the 20k-cycle fallback timer.
                        bool sentToGem5 = sendCoh(gem5Port, tick,
                            gidOf(nid, sid), gidOf(nid, sid), *coh);
                        if (g_debugUbioPerf) {
                            LogDebug("UBIO",
                                         "[DEBUG-TRACE-4-RECALL] n{} net->gem5 recall-done sendCoh_ret={} reqId={} dstSocket={}",
                                         nid, sentToGem5 ? "true" : "false",
                                         coh->h.reqId, sid);
                        }
                    }
                    if (handled && hasResponse) {
                        if (g_debugUbioPerf) {
                            LogDebug("UBIO", "[DEBUG-TRACE-3] n{} net->UBCC grant, sending {} back to {}:{}",
                                         nid, coherenceMsgTypeName(response.h.type),
                                         coh->h.srcNode, coh->h.srcSocket);
                        }
                        // Response returns to the requester's (node, socket) plane.
                        sendNetworkResponse(
                            response, gidOf(coh->h.srcNode, coh->h.srcSocket));
                    } else if (!handled && isGem5Ingress(coh->h.type)) {
                        if (gem5Done && coh->h.type == CoherenceMessageType::RecallReq) {
                            // gem5 已退出，无法处理 RECALL。合成 RecallResp 返回给 home。
                            // 注意：此时 gem5 的 L1/L2 可能有未写回的 dirty 数据，
                            // 但 barrier 设计保证 verify 在 gem5 退出前完成，
                            // 此路径仅作防御性兜底。
                            LogWarn("UBIO",
                                "[RECALL-PROXY] n{} gem5Done=true, synthesizing RecallResp "
                                "for PA=0x{:x} reqId={} homeNode={}",
                                nid, coh->h.homeLinePa, coh->h.reqId, coh->h.homeNode);
                            CoherenceMessage resp;
                            resp.h = coh->h;
                            resp.h.type = CoherenceMessageType::RecallResp;
                            resp.h.srcNode = nid;
                            resp.h.srcSocket = sid;
                            resp.h.dstNode = coh->h.homeNode;
                            resp.h.dstSocket = coh->h.homeSocket;
                            // 尝试从 DsmDataStore 获取数据，而不是直接填零
                            // DsmDataStore 缓存了最近访问的 DSM 行数据
                            {
                                if (host->dsmData.copyData(coh->h.homeLinePa,
                                                          resp.b.recallResp.data)) {
                                    LogWarn("UBIO",
                                        "[RECALL-PROXY] n{} using DsmDataStore data for PA=0x{:x}",
                                        nid, coh->h.homeLinePa);
                                } else {
                                    panic_if(true,
                                        "gem5 exited with no authoritative recall data "
                                        "node={} socket={} PA=0x{:x} reqId={}",
                                        nid, sid, coh->h.homeLinePa, coh->h.reqId);
                                }
                            }
                            resp.h.flags |= static_cast<uint32_t>(CFLAG_ACCEPTED) |
                                static_cast<uint32_t>(CFLAG_DATA_RETURNED) |
                                static_cast<uint32_t>(CFLAG_HAS_DATA);
                            sendCoh(netPort, tick, gidOf(nid, sid),
                                    gidOf(coh->h.homeNode, coh->h.homeSocket),
                                    resp, true);
                        } else if (gem5Done) {
                            // gem5 已退出，其他 gem5Ingress 消息无法处理，记录告警
                            LogWarn("UBIO",
                                "[WARN-GEM5DONE] n{} gem5Done=true, dropping {} "
                                "reqId={} PA=0x{:x}",
                                nid, coherenceMsgTypeName(coh->h.type),
                                coh->h.reqId, coh->h.homeLinePa);
                        } else {
                            // 正常路径：转发给 gem5
                            if (g_debugUbioPerf) {
                                LogDebug("UBIO", "[DEBUG-TRACE-4] n{} net->gem5 fwd {} reqId={}",
                                             nid, coherenceMsgTypeName(coh->h.type), coh->h.reqId);
                            }
                            bool sentToGem5 = sendCoh(gem5Port, tick,
                                gidOf(nid, sid), gidOf(nid, sid), *coh);
                            if (g_debugUbioPerf) {
                                LogDebug("UBIO",
                                             "[DEBUG-TRACE-4-SEND] n{} net->gem5 sendCoh_ret={} type={} reqId={} src={}:{} dst={}:{}",
                                             nid, sentToGem5 ? "true" : "false",
                                             coherenceMsgTypeName(coh->h.type), coh->h.reqId,
                                             coh->h.srcNode, coh->h.srcSocket,
                                             coh->h.dstNode, coh->h.dstSocket);
                            }
                        }
                    }
                }
                m = ReceiveMessage(port, tick, &st);
                continue;
            }

            if (haAdapter) {
                for (int rep = 0; rep < faultCopies; ++rep) {
                    if (haAdapter->handle(*coh)) continue;

                    CoherenceMessage reject;
                    if (buildHaLegacyReject(*coh, nid, sid, reject)) {
                        LogError("UBIO",
                            "[UBIO-HA-REJECT] unsupported legacy local request "
                            "type={} reqId={} pa=0x{:x}",
                            coherenceMsgTypeName(coh->h.type), coh->h.reqId,
                            coh->h.homeLinePa);
                        panic_if(!sendCoh(gem5Port, tick,
                                          gidOf(nid, sid), gidOf(nid, sid), reject),
                            "HA local legacy reject send failed type={} reqId={}",
                            coherenceMsgTypeName(reject.h.type), reject.h.reqId);
                    } else {
                        LogError("UBIO",
                            "[UBIO-HA-FATAL] unsupported local message type={} reqId={} "
                            "pa=0x{:x}; no legacy UBCC/MetaRNF path exists",
                            coherenceMsgTypeName(coh->h.type), coh->h.reqId,
                            coh->h.homeLinePa);
                        panic_if(true,
                            "HA mode unsupported local message type={} reqId={} pa=0x{:x}",
                            coherenceMsgTypeName(coh->h.type), coh->h.reqId,
                            coh->h.homeLinePa);
                    }
                }
                m = ReceiveMessage(port, tick, &st);
                continue;
            }

            panic_if(!ubcc || !host,
                     "UBCC local dispatch lacks controller/host type={} reqId={}",
                     coherenceMsgTypeName(coh->h.type), coh->h.reqId);

            // MetaRNFReadResp: response from gem5 MetaRNFController (Phase 3)
            if (coh->h.type == CoherenceMessageType::MetaRNFReadResp) {
                host->_metaRNF.enterReentrant();
                host->_metaRNF.handleResp(*coh);
                host->_metaRNF.leaveReentrant();
                // Deferred ops drained at outer loop boundary (after pollAndProcess)
                m = ReceiveMessage(port, tick, &st);
                continue;
            }
            // MetaRNFWriteResp: durable write ack from gem5 (Phase D2)
            if (coh->h.type == CoherenceMessageType::MetaRNFWriteResp) {
                host->_metaRNF.enterReentrant();
                host->_metaRNF.handleWriteResp(*coh);
                host->_metaRNF.leaveReentrant();
                m = ReceiveMessage(port, tick, &st);
                continue;
            }
            // MetaRNFLineReadResp: typed 64B line read response (Phase 2)
            if (coh->h.type == CoherenceMessageType::MetaRNFLineReadResp) {
                host->_metaRNF.enterReentrant();
                host->_metaRNF.handleLineReadResp(*coh);
                host->_metaRNF.leaveReentrant();
                m = ReceiveMessage(port, tick, &st);
                continue;
            }
            // MetaRNFLineWriteResp: typed 64B line write ack (Phase 2)
            if (coh->h.type == CoherenceMessageType::MetaRNFLineWriteResp) {
                host->_metaRNF.enterReentrant();
                host->_metaRNF.handleLineWriteResp(*coh);
                host->_metaRNF.leaveReentrant();
                m = ReceiveMessage(port, tick, &st);
                continue;
            }

            if (!isUbccIngress(coh->h.type)) {
                LogWarn("UBIO", "[ubio:{}] drop unsupported local type={}",
                             nid, coherenceMsgTypeName(coh->h.type));
                m = ReceiveMessage(port, tick, &st);
                continue;
            }

            for (int rep = 0; rep < faultCopies; ++rep) {
                CoherenceMessage response;
                bool hasResponse = false;
                // Wrap UBCC ingress with reentrant guard: any H64 backstore
                // operations triggered during handleUbccMessage will defer their
                // MetaRNF sends, avoiding reentrant sendCoh during port->recv.
                host->_metaRNF.enterReentrant();
                bool handled = handleUbccMessage(*ubcc, *host, nid, sid, *coh, response, hasResponse);
                if (hasResponse) ubcc->stampOuterResponse(response);
                host->_metaRNF.leaveReentrant();
                if (!handled) {
                    LogWarn("UBIO", "[ubio:{}] UBCC unhandled type={}",
                                 nid, coherenceMsgTypeName(coh->h.type));
                    break;
                }
                if (hasResponse) {
                    Port *out = fromNetwork ? netPort : gem5Port;
                    const uint32_t targetGid = fromNetwork
                        ? gidOf(coh->h.srcNode, coh->h.srcSocket)
                        : gidOf(nid, sid);
                    if (fromNetwork) {
                        sendNetworkResponse(response, targetGid);
                    } else {
                        panic_if(!sendCoh(out, tick, gidOf(nid, sid),
                                          targetGid, response, false),
                                  "response send failed type={} reqId={} targetGid={}",
                                  coherenceMsgTypeName(response.h.type),
                                  response.h.reqId, targetGid);
                    }
                }
            }

            m = ReceiveMessage(port, tick, &st);
        }
    };

    LogInfo("UBIO", "[UBIO-RUNLOOP-READY] node={} socket={} tick={} "
            "gem5_port=1 network_port={} h64={}", nid, sid, tick,
            netPort ? 1 : 0, host && host->_h64Host ? 1 : 0);
    uint64_t loop_count = 0;
    uint64_t lastIdleMaintenanceMs = 0;
    while (!(gem5Done && (netPort == nullptr || netDone))) {
        loop_count++;
        // 1. Heartbeat: emitSync for all ports (even silent ones)
        if (loop_count <= 5) { LogDebug("UBIO", "[UBIO-PRE-EMIT] tick={}", tick); }
        if (!gem5Done) EmitSync(gem5Port, tick);
        if (loop_count <= 5) { LogDebug("UBIO", "[UBIO-POST-EMIT] tick={}", tick); }
        if (netPort && !netDone) EmitSync(netPort, tick);
        if (netPort && !netDone) drainReliableResponses();

        // 2. Drain all ready messages from each port
        if (!gem5Done) pollAndProcess(gem5Port, gem5Port, false, &gem5Done);
        if (netPort && !netDone) pollAndProcess(netPort, netPort, true, &netDone);

        // Reliable exit retry/quiesce is wall-clock driven even when PDES tick
        // is frozen. Keep pumping it on every host loop iteration.
        if (!netDone) {
            sendPeerExitActions(peerExitCoordinator.pump(peerExitNowMs()));
            logPeerExitQuiesce();
            // pump() only marks close-ready. Close after every returned action
            // has been offered to the transport, so callback teardown cannot
            // suppress an ACK generated in the same dispatch cycle.
            peerExitCoordinator.finalizeClose();
            if (peerExitComplete) {
                const uint64_t nowMs = peerExitNowMs();
                if (!networkExitStarted ||
                    nowMs - networkExitLastSendMs >= peerExitRetryMs) {
                    networkExitStarted = true;
                    sendNetworkExitRequest();
                }
            }
        }

        // 2.5 Drain deferred H64 MetaRNF operations.  These were enqueued
        // during port message dispatch (reentrantDepth > 0) and must be sent
        // OUTSIDE the port receive/message-dispatch stack to avoid PDES
        // reentrant-send deadlocks.  One deferred send may trigger a callback
        // that creates MORE deferred ops; these are drained in the NEXT outer
        // loop iteration (bounded to avoid starvation).
        // Call stack: main() → while(!done) → drainDeferred() → sendCoh().
        const bool dataPlaneActive = !gem5Done;
        if (dataPlaneActive && host && host->_h64Host)
            host->_h64Host->pumpRetries();
        if (dataPlaneActive && host && host->_metaRNF.hasDeferred()) {
            static int dd_cnt = 0;
            if (host->_metaRNF._debugH64Pdes && (++dd_cnt <= 5 || dd_cnt % 1000 == 0))
                LogDebug("UBIO", "[DEBUG-H64-PDES-DRAIN] n={} cnt={} deferred={} tick={}",
                             nid, dd_cnt, host->_metaRNF._deferredCount, tick);
            host->_metaRNF.drainDeferred();
        }

        if (dataPlaneActive && startupPending) {
            if (!waitBloomReady || !needsBloomReady() || ubcc->allH64BloomSlicesValid()) {
                LogInfo("UBIO", "[BLOOM-READY] home={}:{} enabled={} required={} valid=0x{:x} tick={}",
                        nid, sid, waitBloomReady, needsBloomReady(), bloomValidMask(), tick);
                startupPending = false;
                admitBarrier(startupMask, startupSeq, nid * g_numSockets + sid, false);
            } else {
                panic_if(peerExitNowMs() - startupStartMs >= startupBudgetMs,
                         "BLOOM-READY timeout home={}:{} valid=0x{:x} tick={}",
                         nid, sid, bloomValidMask(), tick);
            }
        }

        // A release send can temporarily backpressure after all arrivals have
        // been observed. Retry only those already-satisfied generations.
        std::vector<BarrierKey> readyBarriers;
        if (dataPlaneActive) {
            for (const auto &kv : barrierArrivals) {
                if (barrierReady(kv.first, kv.second))
                    readyBarriers.push_back(kv.first);
            }
        }
        for (const BarrierKey &bk : readyBarriers)
            releaseBarrier(bk);

        // 3. Advance tick via safeTs
        uint64_t minTs = UINT64_MAX;
        if (!gem5Done) minTs = SafeTimestamp(gem5Port, tick);
        if (netPort && !netDone) {
            uint64_t netSafe = SafeTimestamp(netPort, tick);
            if (netSafe < minTs) minTs = netSafe;
        }
        if (minTs > tick) {
            tick = minTs;
            // Run controller maintenance only when virtual time advances.
            // This expires tombstones and recalls without repeatedly scanning
            // state while PDES is parked at the same timestamp.
            if (dataPlaneActive) {
                if (ubcc) ubcc->wakeup();
                if (host) {
                    host->pumpH64BloomScanRetry();
                    host->advanceH64Coverage();
                    host->advancePendingGrantReads(tick);
                }
            }
        } else {
            // Retry ready protocol work at the existing safe tick. Wall time
            // only bounds polling frequency; it never expires a simulated lease.
            const uint64_t nowMs=peerExitNowMs();
            if(dataPlaneActive && nowMs-lastIdleMaintenanceMs>=10) {
                lastIdleMaintenanceMs=nowMs;
                if(ubcc) ubcc->wakeup();
                if(host) host->advancePendingGrantReads(tick);
            }
            // Bounded by a peer: do NOT drift forward with ++tick (that let the
            // native side crawl billions of ticks ahead of gem5, skewing message
            // timestamps into gem5's far future). Yield and re-poll instead, so
            // we stay clock-locked to the slowest peer.
            std::this_thread::yield();
        }
        // 3.3/4.6: Drain delayed fault-injection queue (reorder/delay)
        if (dataPlaneActive && ((ubcc && host) || haAdapter))
            drainDelayedQueue(gem5Port, netPort, nid, sid, ubcc.get(),
                              host.get(), haAdapter.get(), tick);

        // The local cache PE may have exited while a remote PE is consuming a
        // Home terminal receipt. Recovery does not require that PE to rendezvous.
        if (!netDone) {
            if (ubcc) ubcc->pumpOuterFences();
            if (haAdapter) haAdapter->advance();
        }

        // Fire any expired backstore fills (T_ubio_dram).  Tick-gated deferred
        // callbacks simulate real DRAM read latency.
        if (dataPlaneActive && host) {
            host->drainPendingFills(tick);
            host->drainPendingBackstoreAcks(tick);
            host->dsmData.drain(tick);
            host->drainPendingDataResponses();
            host->wakeAfter();
        } else if (dataPlaneActive && haHost) {
            haHost->dsmData.drain(tick);
            if (haAdapter) haAdapter->advance();
        }
    }

    writeSnapshot(true);
    // 3.4: Dump ResidentDir performance counters
    if (ubcc) LogInfo("UBIO", "{}", ubcc->responsibilitySnapshot(true));
    if (haController) LogInfo("UBIO", "{}", haController->responsibilitySnapshot(nid, sid, true));
    LogInfo("UBIO", "[HOME-TRANSPORT-STATE] home={}:{} final=1 pending_responses={} "
        "delayed_messages={} pending_data_requests={} pending_ha_requests={} pending_ha_outputs={} armed_injections={}",
        nid, sid, reliableResponses.size(), g_delayedQueue.size(),
        host ? host->pendingDataRequests.size() : 0,
        haAdapter ? haAdapter->requests.size() : 0,
        haAdapter ? haAdapter->pendingHAOutputs.size() : 0, g_orderInjections.size());
    if(host) LogInfo("UBIO", "[RU-AFTER-STATE] home={}:{} final=1 waiters={} receipts={}",
        nid,sid,host->ruAfterWaiters.size(),host->ruAfterLedger.size());
    if (ubcc && host) {
        LogInfo("UBIO", "[UBCC-STATS-PHASE] ubio_final");
        ubcc->directory().dumpStatsJson();
        LogInfo("UBIO", "[UBCC-STATS] {}", ubcc->dumpStatsJson());
        LogInfo("UBIO", "[UBCC-STATS] {{\"asyncWbCount\":{}}}",
                ubcc->getAsyncWbCount());
        LogInfo("UBIO", "[UBCC-STATS] {{\"h64ExactLiveKnown\":{},\"h64ExactLiveCount\":{}}}",
                host->h64ExactCoverageKnown() ? 1 : 0, host->h64ExactLiveCount());
    }

    TerminatePort(gem5Port);
    DestroyPort(gem5Port);
    DestroyPort(netPort);
    return peerExitFailed ? 1 : 0;
}
