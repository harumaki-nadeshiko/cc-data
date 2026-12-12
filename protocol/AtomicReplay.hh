#ifndef CC_EP_ATOMIC_REPLAY_HH
#define CC_EP_ATOMIC_REPLAY_HH
#include "CoherenceMessage.hh"
#include <map>
#include <set>
#include <tuple>
#include <stdexcept>
namespace cc { namespace glob {
struct StreamKey {
    uint64_t session = 0;
    uint16_t node = 0, socket = 0;
    bool operator<(const StreamKey &o) const
    { return std::tie(session,node,socket) < std::tie(o.session,o.node,o.socket); }
};
struct AtomicKey {
    StreamKey stream;
    uint64_t reqId = 0;
    bool operator<(const AtomicKey &o) const
    { return stream < o.stream || (!(o.stream < stream) && reqId < o.reqId); }
    bool operator==(const AtomicKey &o) const { return !(*this<o) && !(o<*this); }
};
inline AtomicKey atomicKey(const CoherenceMessage &m)
{ return {{m.b.atomicReq.sessionId,m.h.srcNode,m.h.srcSocket},m.h.reqId}; }
struct Fingerprint {
    uint64_t line = 0;
    UBAtomicReqBody desc;
    explicit Fingerprint(const CoherenceMessage &m)
        : line(m.h.homeLinePa), desc(m.b.atomicReq) { desc.retireThrough = 0; }
    bool operator==(const Fingerprint &o) const
    { return line == o.line && std::memcmp(&desc,&o.desc,sizeof(desc)) == 0; }
};
struct ReplayEntry {
    Fingerprint fingerprint;
    bool completed = false;
    UBAtomicRespBody result;
    explicit ReplayEntry(const CoherenceMessage &m) : fingerprint(m) {}
};
class AtomicReplay {
    struct Stream {
        uint64_t retired = 0;
        std::map<uint64_t,ReplayEntry> entries;
    };
    std::map<StreamKey,Stream> streams;
    size_t window, maxStreams;
    std::map<AtomicKey,StreamKey> continuationCredits;
  public:
    explicit AtomicReplay(size_t w = 64, size_t s = 256)
        : window(w), maxStreams(s) {}
    AtomicStatus lookup(const CoherenceMessage &m, UBAtomicRespBody *out = nullptr) const
    {
        const auto k = atomicKey(m);
        auto s = streams.find(k.stream);
        if (!k.reqId || !k.stream.session) return AtomicStatus::InvalidArgument;
        if (s == streams.end()) return AtomicStatus::RetryableBusy; // absent
        if (k.reqId <= s->second.retired) return AtomicStatus::StaleRequest;
        auto e = s->second.entries.find(k.reqId);
        if (e == s->second.entries.end()) return AtomicStatus::RetryableBusy;
        if (!(e->second.fingerprint == Fingerprint(m))) return AtomicStatus::ProtocolError;
        if (!e->second.completed) return AtomicStatus::InProgress;
        if (out) *out = e->second.result;
        return AtomicStatus::Completed;
    }
    bool reserve(const CoherenceMessage &m, const AtomicKey *continuation = nullptr)
    {
        const auto k = atomicKey(m);
        if (lookup(m) != AtomicStatus::RetryableBusy) return false;
        if (!streams.count(k.stream) && streams.size() >= maxStreams) return false;
        auto &s = streams[k.stream];
        // Bound both entries and the sequence span; holes cannot exhaust memory.
        size_t held=0;
        for(const auto &c:continuationCredits)
            if(!(c.second<k.stream) && !(k.stream<c.second)) ++held;
        const bool use=continuation && continuationCredits.count(*continuation);
        if (s.entries.size()+held-(use?1:0) >= window || k.reqId - s.retired > window) return false;
        if(!s.entries.emplace(k.reqId, ReplayEntry(m)).second) return false;
        if(use) continuationCredits.erase(*continuation);
        return true;
    }
    bool reserveContinuation(const CoherenceMessage &m) {
        const auto k=atomicKey(m);
        auto &s=streams.at(k.stream);
        size_t held=0;
        for(const auto &c:continuationCredits)
            if(!(c.second<k.stream) && !(k.stream<c.second)) ++held;
        if(s.entries.size()+held>=window) return false;
        continuationCredits.emplace(k,k.stream); return true;
    }
    void releaseContinuation(const AtomicKey &k) { continuationCredits.erase(k); }
    bool retired(const AtomicKey &k) const {
        auto s=streams.find(k.stream);
        return s!=streams.end() && k.reqId<=s->second.retired;
    }
    size_t continuationOccupancy() const { return continuationCredits.size(); }
    size_t inflight() const {
        size_t n=0; for(const auto &s:streams) for(const auto &e:s.second.entries) n+=!e.second.completed; return n;
    }
    void unreserve(const CoherenceMessage &m) {
        auto k=atomicKey(m); streams.at(k.stream).entries.erase(k.reqId);
    }
    void commit(const CoherenceMessage &m, const UBAtomicRespBody &r)
    {
        auto k = atomicKey(m);
        auto &e = streams.at(k.stream).entries.at(k.reqId);
        if (e.completed) throw std::logic_error("atomic double commit");
        e.result = r; e.completed = true;
    }
    bool retire(StreamKey k, uint64_t through)
    {
        auto i = streams.find(k);
        if (i == streams.end()) return through == 0;
        auto &s = i->second;
        if (through <= s.retired) return true;
        // Never retire over an unaccepted request, in-progress request, or hole.
        if (through - s.retired > window) return false;
        for (uint64_t n = s.retired + 1; n <= through; ++n) {
            auto e = s.entries.find(n);
            if (e == s.entries.end() || !e->second.completed) return false;
        }
        s.entries.erase(s.entries.begin(), s.entries.upper_bound(through));
        s.retired = through; // session lifetime, no wall-clock expiry
        return true;
    }
    size_t occupancy() const {
        size_t n=0; for (auto &s:streams) n+=s.second.entries.size(); return n;
    }
};
// Requester-side contiguous watermark. A stream is fixed to one Home/socket.
struct AtomicRetirement {
    uint64_t through = 0;
    std::set<uint64_t> holes;
    uint64_t received(uint64_t id) {
        if (id > through) holes.insert(id);
        while (holes.erase(through+1)) ++through;
        return through;
    }
};
} }
#endif
