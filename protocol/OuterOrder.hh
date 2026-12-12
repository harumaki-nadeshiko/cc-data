#ifndef CC_PROTOCOL_OUTER_ORDER_HH
#define CC_PROTOCOL_OUTER_ORDER_HH

#include <cstddef>
#include <cstdint>
#include <map>
#include <tuple>
#include <vector>

namespace cc { namespace order {

enum class Domain : uint8_t { Inner = 0, Outer = 1, System = 2 };
enum class AccessClass : uint8_t { All = 0, Loads = 1, Stores = 2 };
enum class FenceKind : uint8_t { Dmb = 0, Dsb = 1 };

struct Stream {
    uint64_t session = 0;
    uint32_t cpu = 0, context = 0;
    uint64_t generation = 0;
    bool operator<(const Stream &o) const {
        return std::tie(session, cpu, context, generation) <
               std::tie(o.session, o.cpu, o.context, o.generation);
    }
    bool operator==(const Stream &o) const {
        return session == o.session && cpu == o.cpu && context == o.context &&
               generation == o.generation;
    }
};
struct Access {
    Stream stream;
    uint64_t seq = 0, address = 0;
    bool load = false, store = false, acquire = false, release = false;
    Domain domain = Domain::Outer;
};
struct Fence {
    Stream stream;
    uint64_t id = 0, cut = 0;
    FenceKind kind = FenceKind::Dmb;
    Domain domain = Domain::System;
    AccessClass access = AccessClass::All;
};
inline bool sameFence(const Fence &a, const Fence &b) {
    return a.stream == b.stream && a.id == b.id && a.cut == b.cut &&
           a.kind == b.kind && a.domain == b.domain && a.access == b.access;
}
enum StampFlag : uint8_t { Load = 1, Store = 2, Acquire = 4, Release = 8 };
struct Stamp {
    Stream stream{};
    uint64_t seq = 0;
    uint8_t flags = 0;
    Domain domain = Domain::Outer;
    uint8_t reserved[6]{};
};
// Six existing reserved bytes carry a bounded, monotonic perturbation epoch.
// Zero is unarmed. Wire ABI size is unchanged; all retries preserve this tag.
inline uint64_t injectionEpoch(const Stamp &s) {
    uint64_t value = 0;
    for (unsigned i = 0; i < 6; ++i) value |= uint64_t(s.reserved[i]) << (8 * i);
    return value;
}
inline void setInjectionEpoch(Stamp &s, uint64_t value) {
    for (unsigned i = 0; i < 6; ++i) s.reserved[i] = value >> (8 * i);
}
inline Stamp stamp(const Access &a) {
    Stamp s;
    s.stream = a.stream; s.seq = a.seq; s.domain = a.domain;
    s.flags = (a.load ? Load : 0) | (a.store ? Store : 0) |
              (a.acquire ? Acquire : 0) | (a.release ? Release : 0);
    return s;
}
inline bool sameStamp(const Stamp &a, const Stamp &b) {
    return a.stream == b.stream && a.seq == b.seq && a.flags == b.flags &&
           a.domain == b.domain;
}
inline bool selected(const Access &a, Domain d, AccessClass c, bool wideIsh) {
    // Inner accesses are relevant to outer/system fences too. Outer accesses
    // belong to the configured inner domain only in explicit wide-ISH mode.
    return (d != Domain::Inner || a.domain == Domain::Inner || wideIsh) &&
           (c == AccessClass::All || (c == AccessClass::Loads && a.load) ||
            (c == AccessClass::Stores && a.store));
}

enum class ChildKind : uint8_t {
    Grant, StoreCommit, Publication, Upgrade, HAInstall, Atomic, Control
};
struct Child {
    ChildKind kind = ChildKind::Grant;
    uint16_t node = 0, socket = 0, source = 0;
    uint64_t id = 0;
    bool operator<(const Child &o) const {
        return std::tie(kind, node, socket, source, id) <
               std::tie(o.kind, o.node, o.socket, o.source, o.id);
    }
};

// Result consumption is per Home route/session, independently of the CPU
// architecture stream. Out-of-order receipt does not imply cumulative ACK.
class ResultWatermark {
  public:
    explicit ResultWatermark(size_t capacity = 64) : _capacity(capacity) {}
    bool receive(uint64_t id) {
        if (!id || id > _confirmed + _capacity) return false;
        if (id <= _receivedThrough) return true;
        _holes[id] = true;
        while (_holes.erase(_receivedThrough + 1)) ++_receivedThrough;
        return true;
    }
    bool confirm(uint64_t through) {
        if (through > _receivedThrough) return false;
        if (through > _confirmed) _confirmed = through;
        return true;
    }
    bool covers(uint64_t id) const { return id && id <= _confirmed; }
    uint64_t received() const { return _receivedThrough; }
    uint64_t confirmed() const { return _confirmed; }
  private:
    size_t _capacity;
    uint64_t _receivedThrough = 0, _confirmed = 0;
    std::map<uint64_t, bool> _holes;
};

// Header-only reference state is shared by the endpoint and directed histories.
// No wall-clock eviction: only contiguous completion and explicit fence
// consumption retire identities. Recovery children do not allocate demand slots.
class Tracker {
  public:
    struct ChildState { bool visible = false, complete = false; };
    struct Entry {
        Access access;
        bool cpuReturned = false, sealed = false, cancelled = false;
        bool localVisible = false, localComplete = false;
        std::map<Child, ChildState> children;
        bool visible() const {
            if (!localVisible) return false;
            for (const auto &c : children) if (!c.second.visible) return false;
            return true;
        }
        bool complete() const {
            if (!sealed || !localComplete) return false;
            for (const auto &c : children) if (!c.second.complete) return false;
            return true;
        }
    };
    struct State {
        uint64_t next = 1, visible = 0, completed = 0;
        uint64_t nextFence = 1, retiredFence = 0;
        std::map<uint64_t, Entry> entries;
        // Historical audit is not a live Entry, consumes no demand/child credit,
        // and is released with its generation. Children remain in the raw log.
        std::map<uint64_t, Access> audit;
        std::map<uint64_t, Fence> fences;
    };
    explicit Tracker(size_t capacity = 64, size_t streams = 4096,
                     size_t children = 32, size_t fences = 8,
                     bool wideIsh = false)
      : _capacity(capacity), _maxStreams(streams), _maxChildren(children),
        _maxFences(fences), _wideIsh(wideIsh) {}

    bool canAccept(const Access &a) const {
        auto it = _streams.find(a.stream);
        if (it == _streams.end()) {
            const auto base = std::make_tuple(a.stream.session, a.stream.cpu,
                                               a.stream.context);
            auto r = _retiredGenerations.find(base);
            if (r != _retiredGenerations.end() &&
                a.stream.generation <= r->second) return false;
            if (_streams.size() >= _maxStreams) return false;
            return a.seq <= 1;
        }
        const auto &s = it->second;
        if (a.seq && a.seq < s.next) {
            const auto e = s.entries.find(a.seq);
            return e != s.entries.end() && sameAccess(e->second.access, a);
        }
        if ((a.seq && a.seq != s.next) || s.entries.size() >= _capacity)
            return false;
        for (const auto &f : s.fences) {
            const auto after = f.second.access == AccessClass::Stores ?
                AccessClass::Stores : AccessClass::All;
            if (s.next > f.second.cut &&
                selected(a, f.second.domain, after, _wideIsh))
                return false;
        }
        for (const auto &e : s.entries) {
            const auto &p = e.second;
            // RCsc release->acquire plus acquire->younger accesses. Release
            // also closes cumulative read/permission children, across Homes.
            if (((a.release || (a.acquire && p.access.release)) ||
                 p.access.acquire) && !p.complete()) return false;
        }
        return true;
    }
    uint64_t registerAccess(Access a) {
        if (!canAccept(a)) return 0;
        // Local emptiness is not sufficient for endpoint generation retirement.
        // The owner must explicitly retireStream after Home housekeeping ACK.
        if (!_streams.count(a.stream) && _streams.size() >= _maxStreams) return 0;
        auto &s = _streams[a.stream];
        if (a.seq && a.seq < s.next) return a.seq;
        a.seq = s.next++;
        Entry e; e.access = a;
        s.entries.emplace(a.seq, e);
        s.audit.emplace(a.seq, a);
        return a.seq;
    }
    Entry *find(const Stream &stream, uint64_t seq) {
        auto s = _streams.find(stream);
        if (s == _streams.end()) return nullptr;
        auto e = s->second.entries.find(seq);
        return e == s->second.entries.end() ? nullptr : &e->second;
    }
    const Entry *find(const Stream &stream, uint64_t seq) const {
        auto s = _streams.find(stream);
        if (s == _streams.end()) return nullptr;
        auto e = s->second.entries.find(seq);
        return e == s->second.entries.end() ? nullptr : &e->second;
    }
    bool addChild(const Stream &stream, uint64_t seq, const Child &child) {
        auto e = find(stream, seq);
        if (!e) return false;
        if (e->children.count(child)) return true;
        if (e->sealed) return false;
        // Retryable-busy attempts are terminal, carry no remaining causal
        // responsibility, and must not consume a child's finite live credit.
        if (e->children.size() >= _maxChildren)
            for (auto c = e->children.begin(); c != e->children.end();) {
                if (c->second.complete) c = e->children.erase(c); else ++c;
            }
        if (e->children.size() >= _maxChildren) return false;
        e->children.emplace(child, ChildState{});
        return true;
    }
    bool childVisible(const Stream &stream, uint64_t seq, const Child &child) {
        auto e = find(stream, seq);
        if (!e) return retired(stream, seq);
        auto c = e->children.find(child);
        if (c == e->children.end()) return false;
        c->second.visible = true; advance(stream); return true;
    }
    bool childComplete(const Stream &stream, uint64_t seq, const Child &child) {
        auto e = find(stream, seq);
        if (!e) return retired(stream, seq);
        auto c = e->children.find(child);
        if (c == e->children.end()) return false;
        c->second.visible = c->second.complete = true;
        advance(stream); return true;
    }
    bool markVisible(const Stream &stream, uint64_t seq) {
        auto e = find(stream, seq);
        if (!e) return retired(stream, seq);
        e->localVisible = true; advance(stream); return true;
    }
    bool refineAtomic(const Stream &stream, uint64_t seq, bool didWrite,
                      bool acquire, bool release) {
        auto e = find(stream, seq);
        if (!e || e->sealed) return false;
        e->access.load = true; e->access.store = didWrite;
        e->access.acquire = acquire; e->access.release = didWrite && release;
        _streams.at(stream).audit.at(seq) = e->access;
        return true;
    }
    bool markComplete(const Stream &stream, uint64_t seq, bool seal = true) {
        auto e = find(stream, seq);
        if (!e) return retired(stream, seq);
        e->cpuReturned = e->localVisible = e->localComplete = true;
        e->sealed |= seal;
        advance(stream); return true;
    }
    bool seal(const Stream &stream, uint64_t seq) {
        auto e = find(stream, seq);
        if (!e) return retired(stream, seq);
        e->sealed = true; advance(stream); return true;
    }
    bool cancel(const Stream &stream, uint64_t seq) {
        auto e = find(stream, seq);
        if (!e) return retired(stream, seq);
        e->cancelled = e->sealed = e->localVisible = e->localComplete = true;
        _streams.at(stream).audit.erase(seq);
        advance(stream); return true;
    }
    bool cancelPendingPublication(const Stream &stream, uint64_t seq) {
        auto e = find(stream, seq);
        if (!e) return retired(stream, seq);
        e->cancelled = e->localVisible = e->localComplete = true;
        advance(stream); return true;
    }
    bool beginFence(Fence &f) {
        auto i = _streams.find(f.stream);
        if (i == _streams.end()) {
            const auto old = _retiredGenerations.find(
                std::make_tuple(f.stream.session, f.stream.cpu, f.stream.context));
            if (old != _retiredGenerations.end() &&
                f.stream.generation <= old->second) return false;
            if (_streams.size() >= _maxStreams || f.cut) return false;
            i = _streams.emplace(f.stream, State{}).first;
        }
        auto &s = i->second;
        if (f.id && f.id <= s.retiredFence) return true;
        if (f.id && s.fences.count(f.id))
            return sameFence(s.fences.at(f.id), f);
        if (f.cut >= s.next || s.fences.size() >= _maxFences ||
            (f.id && f.id != s.nextFence)) return false;
        f.id = s.nextFence++;
        s.fences.emplace(f.id, f);
        return true;
    }
    bool fenceReady(const Fence &f) const {
        auto it = _streams.find(f.stream);
        if (it == _streams.end() || f.cut >= it->second.next) return false;
        for (const auto &e : it->second.entries) {
            if (e.first > f.cut) break;
            if (selected(e.second.access, f.domain, f.access, _wideIsh) &&
                !e.second.complete()) return false;
        }
        return true;
    }
    bool consumeFence(const Fence &f) {
        auto i = _streams.find(f.stream);
        if (i == _streams.end()) return false;
        auto &s = i->second;
        if (f.id <= s.retiredFence) return true;
        if (f.id != s.retiredFence + 1 || !fenceReady(f)) return false;
        auto e = s.fences.find(f.id);
        if (e == s.fences.end() || !sameFence(e->second, f)) return false;
        s.fences.erase(e); s.retiredFence = f.id; return true;
    }
    bool drained(const Stream &stream) const {
        auto i = _streams.find(stream);
        return i == _streams.end() ||
            (i->second.entries.empty() && i->second.fences.empty());
    }
    bool retired(const Stream &stream, uint64_t seq) const {
        auto i = _streams.find(stream);
        if (seq && i != _streams.end() && seq <= i->second.completed) return true;
        auto g = _retiredGenerations.find(
            std::make_tuple(stream.session, stream.cpu, stream.context));
        return seq && g != _retiredGenerations.end() && stream.generation <= g->second;
    }
    // Caller proves endpoint housekeeping/drain before retiring a generation.
    // A compact per-PE high-watermark rejects delayed old generation requests.
    bool retireStream(const Stream &stream) {
        auto i = _streams.find(stream);
        if (i == _streams.end()) return true;
        if (!drained(stream)) return false;
        const auto key = std::make_tuple(stream.session, stream.cpu, stream.context);
        auto g = _retiredGenerations.find(key);
        if (g == _retiredGenerations.end() && _retiredGenerations.size() >= _maxStreams)
            return false;
        auto &generation = _retiredGenerations[key];
        if (generation < stream.generation) generation = stream.generation;
        _streams.erase(i); return true;
    }
    const std::map<Stream, State> &streams() const { return _streams; }
    size_t pending() const {
        size_t n = 0; for (const auto &s : _streams) n += s.second.entries.size();
        return n;
    }
    size_t capacity() const { return _capacity; }
  private:
    static bool sameAccess(const Access &a, const Access &b) {
        return sameStamp(stamp(a), stamp(b)) && a.address == b.address;
    }
    void advance(const Stream &stream) {
        auto &s = _streams.at(stream);
        for (;;) {
            auto e = s.entries.find(s.visible + 1);
            if (e == s.entries.end() || !e->second.visible()) break;
            ++s.visible;
        }
        for (;;) {
            auto e = s.entries.find(s.completed + 1);
            if (e == s.entries.end() || !e->second.complete()) break;
            ++s.completed;
            s.entries.erase(e);
        }
        if (s.visible < s.completed) s.visible = s.completed;
    }
    size_t _capacity, _maxStreams, _maxChildren, _maxFences;
    bool _wideIsh;
    std::map<Stream, State> _streams;
    std::map<std::tuple<uint64_t, uint32_t, uint32_t>, uint64_t> _retiredGenerations;
};

} } // namespace cc::order
#endif
