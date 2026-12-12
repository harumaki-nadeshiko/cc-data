#ifndef CC_PROTOCOL_RU_RECOVERY_HH
#define CC_PROTOCOL_RU_RECOVERY_HH
#include <cstdint>
#include <cstddef>
#include <tuple>
#include <map>
namespace cc::ru {
constexpr uint8_t WireVersion=1, SplitCapability=1;
enum class ReadStatus : uint8_t { Grant=0, PendingOwned, SplitRequired, WaitAfter, RetryLater, RecoveryBlocked };
enum class Phase : uint8_t { SplitData, SplitClear, SplitUpgrade, ReadyLocal, WaitPublication, WaitDone, Complete };
struct Identity {
    uint64_t session=0,line=0,reqId=0,baseEpoch=0;
    uint16_t requester=0,source=0,home=0,socket=0;
    bool operator<(const Identity &o) const {
        return std::tie(session,line,reqId,baseEpoch,requester,source,home,socket)<
               std::tie(o.session,o.line,o.reqId,o.baseEpoch,o.requester,o.source,o.home,o.socket);
    }
};
enum class EvictKind : uint8_t { SharedDropHint=0, CleanOwnerReturn=1, DirtyOwnerReturn=2 };
struct After {
    uint64_t session=0,reqId=0,epoch=0;
    uint16_t source=0;
    EvictKind kind=EvictKind::SharedDropHint;
    bool operator==(const After &o) const {
        return session==o.session && reqId==o.reqId && epoch==o.epoch && source==o.source && kind==o.kind;
    }
};
// Completion receipts have no TTL. Capacity pressure blocks admission instead
// of turning an unknown predecessor into a completed one.
class AfterLedger {
    using Key=std::tuple<uint16_t,uint64_t,uint64_t,uint16_t,uint64_t>;
    struct Receipt { After after; bool done=false; };
    std::map<Key,Receipt> receipts;
    size_t limit;
    static Key key(uint16_t node,uint64_t line,const After &a) {
        return {node,line,a.session,a.source,a.reqId};
    }
  public:
    explicit AfterLedger(size_t capacity=4096):limit(capacity) {}
    bool admit(uint16_t node,uint64_t line,const After &a) {
        auto k=key(node,line,a);auto i=receipts.find(k);
        if(i!=receipts.end()) return i->second.after==a;
        if(receipts.size()>=limit || !a.reqId) return false;
        receipts.emplace(k,Receipt{a,false});return true;
    }
    bool complete(uint16_t node,uint64_t line,const After &a) {
        auto i=receipts.find(key(node,line,a));
        if(i==receipts.end() || !(i->second.after==a)) return false;
        i->second.done=true;return true;
    }
    bool done(uint16_t node,uint64_t line,const After &a) const {
        if(!a.reqId) return true;
        auto i=receipts.find(key(node,line,a));
        return i!=receipts.end() && i->second.after==a && i->second.done;
    }
    bool consume(uint16_t node,uint64_t line,const After &a) {
        if(!done(node,line,a)) return false;
        receipts.erase(key(node,line,a));return true;
    }
    size_t size() const { return receipts.size(); }
};
// Exhaustion changes backoff/diagnostics, never drops the parent's obligation.
struct Retry {
    uint64_t next=0,attempts=0;
    bool blocked=false;
    bool due(uint64_t now) const { return now>=next; }
    void sent(uint64_t now) {
        ++attempts; blocked=attempts>8;
        next=now+(blocked ? 1000000000ULL : (1000000ULL << (attempts>7?7:attempts-1)));
    }
    void progress() { attempts=0; blocked=false; next=0; }
};
}
#endif
