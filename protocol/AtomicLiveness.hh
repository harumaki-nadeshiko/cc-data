#ifndef CC_EP_ATOMIC_LIVENESS_HH
#define CC_EP_ATOMIC_LIVENESS_HH
#include "AtomicReservation.hh"
#include <algorithm>
#include <deque>
#include <optional>
namespace cc { namespace glob {
// Shared policy only: directory, data, children and transport stay at Home.
class AtomicLiveness {
  public:
    struct Parent {
        AtomicKey key;
        MonitorId monitor;
        uint64_t ticket=0, accepted=0;
        bool atomic=false, ll=false;
        uint8_t kind=0;
    };
    struct Turn {
        Parent parent;
        ReservationToken token;
        uint64_t deadline=0, generation=0;
        bool claimed=false;
    };
    struct Line { std::deque<Parent> queue; std::optional<Turn> turn; };
    struct Progress { uint64_t accepted=0, returned=0, success=0; };
    std::map<uint64_t,Line> lines;
    std::map<std::tuple<uint64_t,uint16_t,uint16_t,MonitorId>,Progress> monitors;
    uint64_t grants=0,releases=0,expiries=0,maxAge=0;
  private:
    uint64_t nextTicket=1,nextGeneration=1;
  public:
    static constexpr size_t QueueDepth=32, MaxParents=256;
    const Parent *front(uint64_t line) const {
        auto i=lines.find(line); return i==lines.end() || i->second.queue.empty() ? nullptr:&i->second.queue.front();
    }
    const Turn *turn(uint64_t line) const {
        auto i=lines.find(line); return i==lines.end() || !i->second.turn ? nullptr:&*i->second.turn;
    }
    bool continuation(const CoherenceMessage &m) const {
        const auto *t=turn(m.h.homeLinePa); const auto &d=m.b.atomicReq;
        return t && !t->claimed && d.op==AtomicOp::StoreConditional &&
            t->token.id==d.reservationId && t->token.epoch==d.reservationEpoch &&
            t->parent.monitor==d.monitor && !(t->parent.key.stream<atomicKey(m).stream) &&
            !(atomicKey(m).stream<t->parent.key.stream);
    }
    const Parent *find(uint64_t line,const AtomicKey &k,uint8_t kind=0) const {
        auto i=lines.find(line); if(i==lines.end()) return nullptr;
        for(const auto &p:i->second.queue) if(p.key==k && p.kind==kind) return &p;
        return nullptr;
    }
    bool admit(uint64_t line,const AtomicKey &k,MonitorId monitor,bool atomic,bool ll,
               uint64_t now,uint8_t kind=0) {
        if(find(line,k,kind)) return true;
        auto &s=lines[line];
        if(s.queue.size()>=QueueDepth || waiters()>=MaxParents) return false;
        if(ll) for(const auto &p:s.queue)
            if(p.ll && p.monitor==monitor && !(p.key.stream<k.stream) && !(k.stream<p.key.stream)) return false;
        s.queue.push_back({k,monitor,nextTicket++,now,atomic,ll,kind});
        if(atomic) ++monitors[{k.stream.session,k.stream.node,k.stream.socket,monitor}].accepted;
        return true;
    }
    bool eligible(uint64_t line,const AtomicKey &k,uint8_t kind=0) const {
        auto *p=front(line); return !turn(line) && p && p->key==k && p->kind==kind;
    }
    Parent begin(uint64_t line,uint64_t now) {
        auto &s=lines.at(line); auto p=s.queue.front(); s.queue.pop_front();
        maxAge=std::max(maxAge,now-p.accepted); return p;
    }
    uint64_t protect(uint64_t line,const Parent &p,const ReservationToken &token,uint64_t now) {
        Turn t{p,token,now+AtomicLeaseTicks,nextGeneration++,false};
        t.token.turnGeneration=t.generation; lines[line].turn=t; ++grants; return t.generation;
    }
    void claim(uint64_t line) { lines.at(line).turn->claimed=true; }
    void release(uint64_t line,const AtomicKey &ll,bool expired=false) {
        auto i=lines.find(line); if(i==lines.end() || !i->second.turn || !(i->second.turn->parent.key==ll)) return;
        i->second.turn.reset(); ++releases; expiries+=expired;
    }
    bool cancelQueued(uint64_t line,const AtomicKey &ll,const MonitorId &m) {
        auto i=lines.find(line); if(i==lines.end()) return false;
        for(auto p=i->second.queue.begin();p!=i->second.queue.end();++p)
            if(p->key==ll && p->monitor==m && p->ll) { i->second.queue.erase(p); return true; }
        return false;
    }
    void eraseQueued(uint64_t line,const AtomicKey &key,uint8_t kind) {
        auto i=lines.find(line); if(i==lines.end()) return;
        auto &q=i->second.queue;
        q.erase(std::remove_if(q.begin(),q.end(),[&](const Parent &p) {
            return p.key==key && p.kind==kind;
        }),q.end());
    }
    void returned(const CoherenceMessage &m,bool success) {
        auto k=atomicKey(m); auto &p=monitors[{k.stream.session,k.stream.node,k.stream.socket,m.b.atomicReq.monitor}];
        ++p.returned; p.success+=success;
    }
    size_t waiters() const { size_t n=0; for(const auto &l:lines) n+=l.second.queue.size(); return n; }
    size_t turns() const { size_t n=0; for(const auto &l:lines) n+=bool(l.second.turn); return n; }
    bool pinned(uint64_t line) const { return turn(line) || front(line); }
};
} }
#endif
