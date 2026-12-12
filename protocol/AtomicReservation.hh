#ifndef CC_EP_ATOMIC_RESERVATION_HH
#define CC_EP_ATOMIC_RESERVATION_HH
#include "AtomicReplay.hh"
#include <vector>
namespace cc { namespace glob {
// Bounds in simulated ps: 4 x (256 admitted transactions x 2 us service),
// plus 32 constrained CPU pairs x 1 us, rounded up to 3 ms. No replay renews it.
static constexpr uint64_t AtomicLeaseTicks = 3000000000ULL;
struct ReservationToken {
    uint64_t id = 0, epoch = 0, line = 0;
    StreamKey holder;
    MonitorId monitor;
    AtomicKey ll;
    uint64_t turnGeneration = 0;
    ReservationReleaseReason reason = ReservationReleaseReason::OwnerCancel;
};
struct Lease { ReservationToken token; uint64_t expires = 0; };
struct ValidatedClaim { bool valid = false; ReservationToken token; };
class AtomicReservation {
    std::map<uint64_t,Lease> leases;
    std::set<AtomicKey> credits;
    size_t capacity;
    uint64_t next = 1;
  public:
    explicit AtomicReservation(size_t n=256) : capacity(n) {}
    bool available() const { return leases.size()+credits.size() < capacity; }
    bool acquire(const AtomicKey &k) {
        if(credits.count(k)) return true;
        return available() && credits.insert(k).second;
    }
    void releaseCredit(const AtomicKey &k) { credits.erase(k); }
    void setGeneration(uint64_t id,uint64_t generation) { leases.at(id).token.turnGeneration=generation; }
    ReservationToken reserve(uint64_t line, StreamKey holder, uint64_t epoch,
        uint64_t now=0, MonitorId monitor={}, AtomicKey ll={}, uint64_t generation=0) {
        if(ll.reqId) { if(!credits.erase(ll)) return {}; }
        else if(!available()) return {};
        ReservationToken t{next++,epoch,line,holder,monitor,ll,generation};
        leases.emplace(t.id,Lease{t,now+AtomicLeaseTicks}); return t;
    }
    std::vector<ReservationToken> revoke(uint64_t line) {
        std::vector<ReservationToken> result;
        for(auto i=leases.begin();i!=leases.end();) {
            if(i->second.token.line==line) { result.push_back(i->second.token); i=leases.erase(i); }
            else ++i;
        }
        return result;
    }
    ReservationToken cancel(const AtomicKey &ll, const MonitorId &monitor,
                            uint64_t id=0, uint64_t epoch=0) {
        for(auto i=leases.begin();i!=leases.end();++i) {
            const auto t=i->second.token;
            if(t.ll==ll && t.monitor==monitor && (!id || t.id==id) && (!epoch || t.epoch==epoch)) {
                leases.erase(i); return t;
            }
        }
        return {};
    }
    std::vector<ReservationToken> expire(uint64_t now) {
        std::vector<ReservationToken> result;
        for(auto i=leases.begin();i!=leases.end();) {
            if(i->second.expires<=now) { result.push_back(i->second.token); i=leases.erase(i); }
            else ++i;
        }
        return result;
    }
    ValidatedClaim consume(uint64_t line, StreamKey holder, uint64_t id, uint64_t epoch,
                           MonitorId monitor={}, uint64_t now=0) {
        auto i=leases.find(id);
        if(i==leases.end()) return {};
        const auto t=i->second.token;
        if(t.line!=line || t.epoch!=epoch || t.holder<holder || holder<t.holder ||
           !(t.monitor==monitor) || i->second.expires<=now) return {};
        leases.erase(i); return {true,t};
    }
    bool validateClaim(const ValidatedClaim &c, uint64_t line) const
    { return c.valid && c.token.line==line; }
    size_t occupancy() const { return leases.size(); }
    size_t reserved() const { return credits.size(); }
};
} }
#endif
