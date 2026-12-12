#ifndef CC_EP_QUIESCE_IDENTITY_HH
#define CC_EP_QUIESCE_IDENTITY_HH
#include <array>
#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <map>
#include <stdexcept>
#include <tuple>

namespace cc { namespace quiesce {
// Admission ledger for one fixed session. Caller retains payload in its
// existing bounded context, not in this ledger. Retirement is explicit.
template<size_t Capacity=4096, size_t Peers=64>
class IdentityLedger {
  public:
    struct Key {
        uint64_t session=0, reqId=0, epoch=0, line=0;
        uint16_t node=0,socket=0,kind=0;
        bool operator<(const Key &o) const {
            return std::tie(session,node,socket,kind,reqId,epoch,line)<
                   std::tie(o.session,o.node,o.socket,o.kind,o.reqId,o.epoch,o.line);
        }
    };
    enum class Result { Accepted, Existing, Sealed, Full, Invalid };
    struct Stats { size_t current=0,peak=0; uint64_t accepted=0,duplicates=0,rejected=0,retired=0; } stats;
  private:
    uint64_t session_;
    unsigned nodes_,sockets_;
    std::array<bool,Peers> sealed_{};
    std::map<Key,bool> records_;
    bool valid(const Key &k) const {
        return session_ && k.session==session_ && k.reqId && k.node<nodes_ && k.socket<sockets_;
    }
  public:
    IdentityLedger(uint64_t session,unsigned nodes,unsigned sockets)
        :session_(session),nodes_(nodes),sockets_(sockets) {
        if(!session || !nodes || !sockets || uint64_t(nodes)*sockets>Peers)
            throw std::invalid_argument("quiesce identity membership");
    }
    bool seal(uint64_t session,unsigned node,unsigned socket) {
        if(session!=session_ || node>=nodes_ || socket>=sockets_) {++stats.rejected;return false;}
        sealed_[node*sockets_+socket]=true; return true;
    }
    Result admit(const Key &k) {
        if(!valid(k)) {++stats.rejected;return Result::Invalid;}
        if(records_.count(k)) {++stats.duplicates;return Result::Existing;}
        if(sealed_[k.node*sockets_+k.socket]) {++stats.rejected;return Result::Sealed;}
        if(records_.size()==Capacity) {++stats.rejected;return Result::Full;}
        records_.emplace(k,false);++stats.accepted;
        stats.current=records_.size();stats.peak=std::max(stats.peak,stats.current);
        return Result::Accepted;
    }
    bool terminal(const Key &k) {
        auto i=records_.find(k);if(i==records_.end()) return false;
        i->second=true;return true;
    }
    bool retire(const Key &k,bool channelRetirementProved) {
        auto i=records_.find(k);
        if(!channelRetirementProved || i==records_.end() || !i->second) return false;
        records_.erase(i);++stats.retired;stats.current=records_.size();return true;
    }
};
} }
#endif
