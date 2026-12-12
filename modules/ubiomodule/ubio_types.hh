#ifndef UBIO_TYPES_HH
#define UBIO_TYPES_HH

#include <cstdint>
#include <cstdio>
#include <array>
#include <algorithm>
#include <cstdlib>
#include <functional>
#include <map>
#include <sstream>
#include <tuple>
#include "protocol/CoherenceMessage.hh"

namespace ubiocc {

using Tick = uint64_t;
using AtomicOp = cc::glob::AtomicOp;
using AtomicStatus = cc::glob::AtomicStatus;

inline Tick curTick() { return 0; }

} // namespace ubiocc

namespace cc::order {

// Transient Home-side order proof shared by the two directory implementations.
// Unlike directory occupancy, these records survive a grant and atomic COMMIT.
// A completed record is compacted only by consumed-fence/ordinary watermarks.
class HomeOrder {
  public:
    using Message = cc::glob::CoherenceMessage;
    using Type = cc::glob::CoherenceMessageType;
    struct Origin {
        uint16_t node = 0;
        Stream stream{};
        bool operator<(const Origin &o) const {
            return std::tie(node, stream) < std::tie(o.node, o.stream);
        }
    };
    struct Key {
        Origin origin;
        uint16_t socket = 0;
        Type type = Type::ReadReq;
        uint64_t line = 0, id = 0;
        bool operator<(const Key &o) const {
            return std::tie(origin, socket, type, line, id) <
                   std::tie(o.origin, o.socket, o.type, o.line, o.id);
        }
    };
    struct Responsibility {
        Stamp stamp{};
        uint64_t since = 0;
        bool done = false;
        bool committed = false;
        uint64_t atomicSession = 0;
        uint64_t terminalEpoch = 0;
        Message request;
        Message response;
        bool responseReady = false;
        bool splitRequired = false;
        bool afterSatisfied = false;
    };
    struct Snapshot {
        size_t ordinary = 0, clear = 0, permission = 0, publication = 0;
        size_t atomicAck = 0, fences = 0, terminal = 0, retained = 0, responsePending = 0;
        uint64_t oldest = 0;
    };
    static constexpr size_t MaxResponsibilities = 4096;
    static constexpr size_t MaxFences = 128;
    static constexpr size_t MaxStreams = 256;

    static bool demand(Type t) {
        return t == Type::ReadReq || t == Type::UpgradeReq ||
               t == Type::WritebackReq || t == Type::HAPermissionReq ||
               t == Type::AtomicReq;
    }
    static Key key(const Message &m) {
        return {{m.h.srcNode, m.h.order.stream}, m.h.srcSocket,
                m.h.type, m.h.homeLinePa, m.h.reqId};
    }
    bool accept(const Message &m, uint64_t now) {
        if (!m.h.order.seq || !demand(m.h.type)) return true;
        const Key k = key(m);
        if (!admitGeneration(k.origin)) return false;
        auto existing = responsibilities_.find(k);
        if (existing != responsibilities_.end())
            return existing->second.stamp.seq == m.h.order.seq &&
                existing->second.stamp.flags == m.h.order.flags &&
                existing->second.stamp.domain == m.h.order.domain &&
                samePayload(existing->second.request, m);
        auto stream = streams_.find(k.origin);
        const unsigned bin = unsigned(m.h.order.domain) * 4 + (m.h.order.flags & 3);
        if (bin >= 12) return false;
        if (stream != streams_.end() && m.h.order.seq <= stream->second.retiredCut[bin])
            return false; // already consumed; never resurrect an old request
        const bool recovery = m.h.type == Type::WritebackReq &&
            m.b.writebackReq.kind == cc::glob::UBWritebackKind::InternalPublication;
        pruneStreams(k.origin);
        stream = streams_.find(k.origin);
        if (responsibilities_.size() >= (recovery ? MaxResponsibilities : MaxResponsibilities - 512) ||
            (stream == streams_.end() && streams_.size() >= MaxStreams)) return false;
        streams_.try_emplace(k.origin);
        Responsibility r;
        r.stamp = m.h.order;
        r.request = m;
        r.since = now;
        if (m.h.type == Type::AtomicReq) r.atomicSession = m.b.atomicReq.sessionId;
        responsibilities_.emplace(k, r);
        return true;
    }
    void complete(const Message &m) {
        auto i = responsibilities_.find(key(m));
        if (i != responsibilities_.end()) i->second.done = true;
    }
    bool completed(const Message &m) const {
        auto i = responsibilities_.find(key(m));
        return i != responsibilities_.end() && i->second.done;
    }
    bool splitReadKnown(const Message &m) const {
        auto i=responsibilities_.find(key(m));
        return i!=responsibilities_.end() && i->second.splitRequired && samePayload(i->second.request,m);
    }
    bool readAfterSatisfied(const Message &m) const {
        auto i=responsibilities_.find(key(m));
        return i!=responsibilities_.end() && i->second.afterSatisfied && samePayload(i->second.request,m);
    }
    bool satisfyReadAfter(const Message &m) {
        auto i=responsibilities_.find(key(m));
        if(i==responsibilities_.end() || !samePayload(i->second.request,m)) return false;
        i->second.afterSatisfied=true;return true;
    }
    bool rememberSplitRead(const Message &m) {
        auto i=responsibilities_.find(key(m));
        if (i==responsibilities_.end() || !samePayload(i->second.request,m)) return false;
        i->second.splitRequired=true;
        return true;
    }
    bool splitUpgradeParentKnown(const Message &m) const {
        const auto &u=m.b.upgradeReq;
        Key parent=key(m); parent.type=Type::ReadReq; parent.id=u.parentReadReqId;
        auto i=responsibilities_.find(parent);
        return i!=responsibilities_.end() && i->second.splitRequired &&
            i->second.request.h.epoch==u.parentReadEpoch &&
            sameStamp(i->second.stamp,m.h.order);
    }
    uint64_t readRequestEpoch(uint64_t line, int node, int socket, uint64_t id,
                              uint64_t fallback) const {
        for (const auto &item:responsibilities_) {
            const auto &k=item.first;
            if (k.type==Type::ReadReq && k.line==line && k.origin.node==node &&
                k.socket==socket && k.id==id) return item.second.request.h.epoch;
        }
        return fallback;
    }
    Stamp stampFor(Type type, uint64_t line, uint16_t node, int socket, uint64_t id) const {
        for (const auto &r : responsibilities_) {
            const auto &k = r.first;
            if (k.type == type && k.line == line && k.origin.node == node &&
                (socket < 0 || k.socket == socket) && k.id == id) return r.second.stamp;
        }
        return {};
    }
    Stamp stampForResponse(const Message &response) const {
        Type request = Type::ReadReq;
        switch (response.h.type) {
          case Type::ReadResp: request = Type::ReadReq; break;
          case Type::UpgradeResp:
          case Type::UpgradeDoneResp: request = Type::UpgradeReq; break;
          case Type::ClearResp:
            // Clear carries the exact grant receipt identity. Its ReadReq may
            // already be compacted by a consumed fence; that lookup must not
            // replace a populated receipt with an empty (or newer) stamp.
            if (response.h.order.seq) return response.h.order;
            request = Type::ReadReq; break;
          case Type::WritebackResp: request = Type::WritebackReq; break;
          default: return response.h.order;
        }
        return stampFor(request, response.h.homeLinePa, response.h.dstNode,
                        response.h.dstSocket, response.h.reqId);
    }
    bool replay(const Message &request, Message &response) const {
        auto i = responsibilities_.find(key(request));
        if (i == responsibilities_.end() || !i->second.responseReady ||
            !cc::order::sameStamp(i->second.stamp, request.h.order) ||
            !samePayload(i->second.request, request)) return false;
        response = i->second.response;
        return true;
    }
    bool rememberResponse(const Message &request, const Message &response) {
        auto i = responsibilities_.find(key(request));
        if (i == responsibilities_.end() ||
            !cc::order::sameStamp(i->second.stamp, request.h.order) ||
            !samePayload(i->second.request, request)) return false;
        // A terminal receipt is immutable, including across duplicate finish.
        if (i->second.responseReady) return false;
        i->second.response = response;
        i->second.responseReady = true;
        return true;
    }
    // For controller entry points whose legacy API predates the wire stamp.
    // The socket is taken from the validated live outstanding, never guessed.
    void completeTuple(Type type, uint64_t line, uint16_t node,
                       int socket, uint64_t id, uint64_t epoch = 0) {
        for (auto &item : responsibilities_) {
            const auto &k = item.first;
            if (k.type == type && k.line == line && k.origin.node == node &&
                (socket < 0 || k.socket == socket) && k.id == id) {
                item.second.done = true;
                item.second.terminalEpoch = epoch;
                if (type==Type::UpgradeReq && item.second.request.b.upgradeReq.parentReadReqId) {
                    const auto &u=item.second.request.b.upgradeReq;
                    for (auto &parent:responsibilities_) {
                        const auto &pk=parent.first;
                        if (pk.type==Type::ReadReq && pk.line==line && pk.origin.node==node &&
                            pk.socket==k.socket && pk.origin.stream==k.origin.stream &&
                            pk.id==u.parentReadReqId && parent.second.request.h.epoch==u.parentReadEpoch &&
                            parent.second.splitRequired && u.recoveryVersion==cc::ru::WireVersion &&
                            sameStamp(parent.second.stamp,item.second.stamp)) {
                            parent.second.done=true;
                            parent.second.terminalEpoch=u.parentReadEpoch;
                        }
                    }
                }
            }
        }
    }
    bool completedTuple(Type type, uint64_t line, uint16_t node,
                        int socket, uint64_t id, uint64_t epoch) const {
        for (const auto &item : responsibilities_) {
            const auto &k = item.first;
            if (k.type == type && k.line == line && k.origin.node == node &&
                (socket < 0 || k.socket == socket) && k.id == id &&
                item.second.done && item.second.terminalEpoch == epoch) return true;
        }
        return false;
    }
    void atomicCommitted(const Message &m) {
        auto i = responsibilities_.find(key(m));
        if (i != responsibilities_.end()) i->second.committed = true;
    }
    void atomicAck(const Message &m) {
        for (auto &item : responsibilities_) {
            const auto &k = item.first;
            auto &r = item.second;
            if (k.type == Type::AtomicReq && k.origin.node == m.h.srcNode &&
                k.socket == m.h.srcSocket && r.atomicSession == m.b.atomicAck.sessionId &&
                k.id <= m.b.atomicAck.retireThrough && r.committed) r.done = true;
        }
    }
    bool processFence(const Message &request, uint64_t now) {
        const auto &b = request.b.outerFenceReq;
        const Origin origin{request.h.srcNode, b.fence.stream};
        const FenceKey k{origin, request.h.srcSocket, b.fence.id,
                         b.fence.id ? 0 : request.h.reqId};
        if (!request.h.reqId || b.version != 1 || (request.h.flags & cc::glob::CFLAG_ORDER_INJECT) ||
            unsigned(b.fence.domain) > 2 || unsigned(b.fence.access) > 2 ||
            unsigned(b.fence.kind) > 1 || b.terminalEvidence > 1 ||
            request.h.srcSocket >= 64) return false;
        if (!b.fence.id && (!b.terminalEvidence || b.acceptedCount ||
            b.fence.domain != Domain::System || b.fence.access != AccessClass::All)) return false;
        if (!admitGeneration(origin)) {
            // A lost housekeeping response may be retried after a newer
            // generation has retired this container. The compact generation
            // watermark is sufficient to reconstruct that terminal receipt.
            auto retiredGeneration = generations_.find(peKey(origin));
            if (retiredGeneration == generations_.end() || !retiredGeneration->second.hasRetired ||
                origin.stream.generation > retiredGeneration->second.retired ||
                b.fence.id || fences_.size() >= MaxFences) return false;
            Pending retired;
            retired.request = request; retired.since = now; retired.terminal = true;
            fences_.emplace(k, retired);
            return true;
        }
        pruneStreams(origin);
        auto s = streams_.find(origin);
        if (s == streams_.end() && streams_.size() >= MaxStreams) return false;
        auto &stream = streams_[origin];
        // Retirement can only consume known terminal identities. Reject an
        // attempt to retire a live fence instead of using it as completion.
        for (const auto &f : fences_)
            if (sameOrigin(f.first.origin, origin) && f.first.socket == k.socket &&
                f.first.id && f.first.id <= b.retireThrough && !f.second.terminal) return false;
        for (auto f = fences_.begin(); f != fences_.end();) {
            if (sameOrigin(f->first.origin, origin) && f->first.socket == k.socket &&
                f->first.id && f->first.id <= b.retireThrough) {
                compact(origin, f->second.request.b.outerFenceReq.fence,
                        request.h.homeNode);
                f = fences_.erase(f);
            } else ++f;
        }
        stream.retireFence[k.socket] = std::max(stream.retireFence[k.socket], b.retireThrough);
        auto old = fences_.find(k);
        if (old != fences_.end()) {
            if (!sameFence(old->second.request.b.outerFenceReq, b) ||
                old->second.request.h.reqId != request.h.reqId) return false;
            old->second.send = true;
            return true;
        }
        if (fences_.size() >= MaxFences) return false;
        Pending p;
        p.request = request;
        p.since = now;
        // A retired duplicate is reconstructible: completedCount always echoes
        // the exact arrival count proved by this identity, not current traffic.
        const bool retired = b.fence.id && b.fence.id <= stream.retireFence[k.socket];
        if (retired && !covered(stream, b.fence, request.h.homeNode, origin.node)) return false;
        p.terminal = retired;
        fences_.emplace(k, p);
        return true;
    }
    template<class Sender>
    void pump(uint16_t home, uint16_t socket, Sender send) {
        for (auto item = fences_.begin(); item != fences_.end();) {
            auto &p = item->second;
            const auto &b = p.request.b.outerFenceReq;
            if (!p.terminal) {
                uint64_t seen = selectedCount(item->first.origin, b.fence, home);
                bool live = false;
                for (const auto &r : responsibilities_)
                    if (sameOrigin(r.first.origin, item->first.origin) && !r.second.done &&
                        selected(r.second.stamp, b.fence, home, item->first.origin.node)) live = true;
                const bool arrivals = b.terminalEvidence ||
                    (b.acceptedCount != 0 && seen == b.acceptedCount);
                p.terminal = !live && arrivals;
                if (p.terminal && !b.fence.id) compact(item->first.origin, b.fence, home);
            }
            if (!p.terminal || !p.send) { ++item; continue; }
            Message out;
            out.h = p.request.h;
            out.h.type = Type::OuterFenceResp;
            out.h.srcNode = home; out.h.srcSocket = socket;
            out.h.dstNode = p.request.h.srcNode; out.h.dstSocket = p.request.h.srcSocket;
            out.b.outerFenceResp = cc::glob::UBOuterFenceRespBody{};
            out.b.outerFenceResp.fence = b.fence;
            out.b.outerFenceResp.completedCount = b.acceptedCount;
            out.b.outerFenceResp.accepted = 1;
            if (send(out)) {
                p.send = false;
                if (!b.fence.id) { item = fences_.erase(item); continue; }
            }
            ++item;
        }
        pruneStreams();
    }
    Snapshot snapshot(uint64_t now) const {
        Snapshot s;
        s.retained = responsibilities_.size();
        for (const auto &item : responsibilities_) {
            if (item.second.done) continue;
            const auto t = item.first.type;
            s.ordinary += t != Type::AtomicReq;
            s.clear += t == Type::ReadReq;
            s.permission += t == Type::HAPermissionReq || t == Type::UpgradeReq;
            s.publication += t == Type::WritebackReq;
            s.atomicAck += t == Type::AtomicReq && item.second.committed;
            s.oldest = std::max(s.oldest, now - std::min(now, item.second.since));
        }
        for (const auto &f : fences_) {
            s.fences += !f.second.terminal;
            s.terminal += f.second.terminal;
            s.responsePending += f.second.terminal && f.second.send;
        }
        return s;
    }
    std::string describe(uint64_t now) const {
        const auto s = snapshot(now);
        std::ostringstream out;
        out << "ordinary_pending=" << s.ordinary << " clear_pending=" << s.clear
            << " permission_pending=" << s.permission << " publication_pending=" << s.publication
            << " atomic_result_ack_pending=" << s.atomicAck << " fence_pending=" << s.fences
            << " fence_terminal=" << s.terminal << " order_retained=" << s.retained
            << " fence_response_pending=" << s.responsePending
            << " oldest_order_age=" << s.oldest;
        return out.str();
    }
    std::string detail(uint64_t now) const {
        std::ostringstream out;
        for (const auto &item : responsibilities_) {
            if (item.second.done) continue;
            const auto &k = item.first;
            const auto &r = item.second;
            out << "[HOME-ORDER-PENDING] node=" << k.origin.node << " socket=" << k.socket
                << " session=" << k.origin.stream.session << " cpu=" << k.origin.stream.cpu
                << " context=" << k.origin.stream.context << " generation=" << k.origin.stream.generation
                << " seq=" << r.stamp.seq << " reqId=" << k.id << " line=" << k.line
                << " type=" << cc::glob::coherenceMsgTypeName(k.type)
                << " age=" << now - std::min(now, r.since) << '\n';
        }
        for (const auto &item : fences_) {
            if (item.second.terminal) continue;
            const auto &f = item.second.request.b.outerFenceReq;
            out << "[HOME-FENCE-PENDING] node=" << item.first.origin.node
                << " socket=" << item.first.socket << " session=" << f.fence.stream.session
                << " cpu=" << f.fence.stream.cpu << " context=" << f.fence.stream.context
                << " generation=" << f.fence.stream.generation << " fence=" << f.fence.id
                << " cut=" << f.fence.cut << " accepted_count=" << f.acceptedCount
                << " age=" << now - std::min(now, item.second.since) << '\n';
        }
        return out.str();
    }

  private:
    struct FenceKey {
        Origin origin;
        uint16_t socket;
        uint64_t id;
        uint64_t transport = 0;
        bool operator<(const FenceKey &o) const {
            return std::tie(origin, socket, id, transport) <
                   std::tie(o.origin, o.socket, o.id, o.transport);
        }
    };
    struct Pending {
        Message request;
        uint64_t since = 0;
        bool terminal = false, send = true;
    };
    struct StreamState {
        bool retirementSeen = false;
        std::array<uint64_t, 12> retiredCut{};
        std::array<uint64_t, 12> archived{};
        std::array<uint64_t, 64> retireFence{};
    };
    std::map<Key, Responsibility> responsibilities_;
    std::map<Origin, StreamState> streams_;
    std::map<FenceKey, Pending> fences_;
    using PeKey = std::tuple<uint16_t, uint64_t, uint32_t, uint32_t>;
    struct Generations { uint64_t newest = 0, retired = 0; bool hasRetired = false; };
    std::map<PeKey, Generations> generations_;
    static PeKey peKey(const Origin &origin) {
        return {origin.node, origin.stream.session, origin.stream.cpu, origin.stream.context};
    }
    bool admitGeneration(const Origin &origin) {
        const auto key = peKey(origin);
        auto i = generations_.find(key);
        if (i == generations_.end()) {
            if (generations_.size() >= MaxStreams) return false;
            i = generations_.emplace(key, Generations{}).first;
        }
        if (i->second.hasRetired && origin.stream.generation <= i->second.retired) return false;
        i->second.newest = std::max(i->second.newest, origin.stream.generation);
        return true;
    }
    void pruneStreams(const Origin &incoming) {
        (void)incoming;
        pruneStreams();
    }
    void pruneStreams() {
        for (auto s = streams_.begin(); s != streams_.end();) {
            auto &generation = generations_.at(peKey(s->first));
            if (s->first.stream.generation >= generation.newest) { ++s; continue; }
            bool olderUnretired = false;
            for (const auto &other : streams_)
                if (peKey(other.first) == peKey(s->first) &&
                    other.first.stream.generation < s->first.stream.generation) olderUnretired = true;
            if (olderUnretired) { ++s; continue; }
            bool retained = false;
            for (const auto &r : responsibilities_) if (sameOrigin(r.first.origin, s->first)) retained = true;
            for (const auto &f : fences_) if (sameOrigin(f.first.origin, s->first)) retained = true;
            // Older generations are retired only after their explicit terminal
            // housekeeping proof consumed all payloads, never on context age.
            if (retained || !s->second.retirementSeen) { ++s; continue; }
            generation.retired = std::max(generation.retired, s->first.stream.generation);
            generation.hasRetired = true;
            s = streams_.erase(s);
        }
    }
    static bool sameOrigin(const Origin &a, const Origin &b) {
        return !(a < b) && !(b < a);
    }
    static bool samePayload(const Message &a, const Message &b) {
        if (a.h.type == Type::ReadReq)
            return a.b.readReq.neededPerm == b.b.readReq.neededPerm &&
                a.h.epoch==b.h.epoch &&
                a.b.readReq.parentReqId==b.b.readReq.parentReqId &&
                a.b.readReq.parentEpoch==b.b.readReq.parentEpoch &&
                a.b.readReq.phaseGeneration==b.b.readReq.phaseGeneration &&
                a.b.readReq.recoveryVersion==b.b.readReq.recoveryVersion &&
                a.b.readReq.capabilities==b.b.readReq.capabilities &&
                a.b.readReq.after==b.b.readReq.after &&
                ((a.h.flags ^ b.h.flags) & cc::glob::CFLAG_WRITE_INTENT) == 0;
        if (a.h.type == Type::UpgradeReq)
            return a.b.upgradeReq.desiredPerm == b.b.upgradeReq.desiredPerm &&
                a.h.epoch==b.h.epoch &&
                a.b.upgradeReq.parentReadReqId==b.b.upgradeReq.parentReadReqId &&
                a.b.upgradeReq.parentReadEpoch==b.b.upgradeReq.parentReadEpoch &&
                a.b.upgradeReq.phaseGeneration==b.b.upgradeReq.phaseGeneration &&
                a.b.upgradeReq.recoveryVersion==b.b.upgradeReq.recoveryVersion &&
                a.b.upgradeReq.cause == b.b.upgradeReq.cause;
        if (a.h.type == Type::WritebackReq) {
            const auto &x = a.b.writebackReq, &y = b.b.writebackReq;
            return x.kind == y.kind && x.disposition == y.disposition &&
                x.hasData == y.hasData && x.byteMask == y.byteMask &&
                x.parentInvalidateReqId == y.parentInvalidateReqId &&
                x.parentInvalidateEpoch == y.parentInvalidateEpoch &&
                x.predecessor==y.predecessor &&
                std::memcmp(x.data, y.data, 64) == 0;
        }
        if (a.h.type == Type::HAPermissionReq) {
            const auto &x = a.b.haPermissionReq, &y = b.b.haPermissionReq;
            return x.operation == y.operation && x.permissionEpoch == y.permissionEpoch &&
                x.byteMask == y.byteMask && std::memcmp(x.reserved, y.reserved, 7) == 0 &&
                std::memcmp(x.data, y.data, 64) == 0;
        }
        return true;
    }
    static bool sameFence(const cc::glob::UBOuterFenceReqBody &a,
                          const cc::glob::UBOuterFenceReqBody &b) {
        return a.fence.stream == b.fence.stream && a.fence.id == b.fence.id &&
            a.fence.cut == b.fence.cut && a.fence.kind == b.fence.kind &&
            a.fence.domain == b.fence.domain && a.fence.access == b.fence.access &&
            a.acceptedCount == b.acceptedCount && a.terminalEvidence == b.terminalEvidence;
    }
    static bool scope(Domain access, const Fence &f, uint16_t home, uint16_t origin) {
        const char *mapping = std::getenv("EP_ORDER_DOMAIN");
        const bool wide = mapping && std::string(mapping) == "wide-ISH";
        if (f.domain == Domain::Inner && wide) return access != Domain::System;
        if (f.domain == Domain::Inner && home == origin) return access != Domain::System;
        if (unsigned(access) > unsigned(f.domain)) return false;
        return f.domain != Domain::Inner || wide || home == origin;
    }
    static bool selected(const Stamp &stamp, const Fence &f, uint16_t home, uint16_t origin) {
        return stamp.seq && stamp.seq <= f.cut && scope(stamp.domain, f, home, origin) &&
            (f.access == AccessClass::All ||
             (f.access == AccessClass::Loads && (stamp.flags & 1)) ||
             (f.access == AccessClass::Stores && (stamp.flags & 2)));
    }
    static bool covered(const StreamState &state, const Fence &f, uint16_t home, uint16_t origin) {
        if (!f.cut) return true;
        for (unsigned domain = 0; domain != 3; ++domain)
            for (unsigned flags = 0; flags != 4; ++flags) {
                Stamp stamp{}; stamp.seq = 1; stamp.flags = flags;
                stamp.domain = static_cast<Domain>(domain);
                if (selected(stamp, f, home, origin) &&
                    state.retiredCut[domain * 4 + flags] < f.cut) return false;
            }
        return true;
    }
    uint64_t selectedCount(const Origin &origin, const Fence &f, uint16_t home) const {
        uint64_t count = 0;
        auto s = streams_.find(origin);
        if (s != streams_.end())
            for (unsigned domain = 0; domain != 3; ++domain)
                for (unsigned flags = 0; flags != 4; ++flags) {
                    Stamp stamp{}; stamp.seq = 1; stamp.flags = flags;
                    stamp.domain = static_cast<Domain>(domain);
                    if (selected(stamp, f, home, origin.node)) {
                        if (f.cut < s->second.retiredCut[domain * 4 + flags]) return UINT64_MAX;
                        count += s->second.archived[domain * 4 + flags];
                    }
                }
        for (const auto &r : responsibilities_)
            if (sameOrigin(r.first.origin, origin) && selected(r.second.stamp, f, home, origin.node)) ++count;
        return count;
    }
    void compact(const Origin &origin, const Fence &f, uint16_t home) {
        auto &s = streams_.at(origin);
        if (!f.id) s.retirementSeen = true;
        for (auto r = responsibilities_.begin(); r != responsibilities_.end();) {
            if (sameOrigin(r->first.origin, origin) && r->second.done &&
                selected(r->second.stamp, f, home, origin.node)) {
                const auto &stamp = r->second.stamp;
                if (unsigned(stamp.domain) < 3) ++s.archived[unsigned(stamp.domain) * 4 + (stamp.flags & 3)];
                r = responsibilities_.erase(r);
            } else ++r;
        }
        for (unsigned domain = 0; domain != 3; ++domain)
            for (unsigned flags = 0; flags != 4; ++flags) {
                Stamp stamp{}; stamp.seq = 1; stamp.flags = flags;
                stamp.domain = static_cast<Domain>(domain);
                if (selected(stamp, f, home, origin.node)) {
                    auto &watermark = s.retiredCut[domain * 4 + flags];
                    watermark = std::max(watermark, f.cut);
                }
            }
    }
};
} // namespace cc::order

#endif
