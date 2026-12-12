#ifndef CC_EP_BOUNDED_QUIESCE_HH
#define CC_EP_BOUNDED_QUIESCE_HH
#include <array>
#include <cstdint>
#include <stdexcept>

namespace cc { namespace quiesce {
// One campaign epoch, one record per configured endpoint. No historical map.
// The transport owner must supply actual channel acknowledgement watermarks;
// an output-queue length of zero is not delivery evidence.
class Coordinator {
  public:
    static constexpr unsigned MaxPeers=64;
    enum class Stage { Running, Sealed, Prepared, Authorized, Blocked, Closed };
    enum class Admission { NewRoot, Existing, Reject };
    struct Counters {
        uint64_t rejected=0, duplicate=0, invalidated=0, blocked=0;
        unsigned current=0, peak=0;
    } counters;
    struct Peer {
        bool sealed=false, prepared=false, closeAck=false;
        uint64_t rootCut=0, version=0, preparedVersion=0;
        uint64_t sent=0, acknowledged=0;
    };
    struct Work {
        uint64_t contexts=0, waiters=0, atomics=0, leases=0;
        uint64_t order=0, io=0, outputs=0, deferred=0;
        bool empty() const {
            return !(contexts||waiters||atomics||leases||order||io||outputs||deferred);
        }
    };
  private:
    std::array<Peer,MaxPeers> peers_{};
    unsigned count_;
    uint64_t epoch_;
    Stage stage_=Stage::Running;
    bool valid(unsigned p,uint64_t epoch) {
        if(p>=count_ || epoch!=epoch_ || stage_==Stage::Closed) {
            ++counters.rejected; return false;
        }
        return true;
    }
  public:
    Coordinator(unsigned count,uint64_t epoch):count_(count),epoch_(epoch) {
        if(!count || count>MaxPeers || !epoch) throw std::invalid_argument("quiesce membership");
        counters.current=counters.peak=count;
    }
    Stage stage() const { return stage_; }
    const Peer &peer(unsigned p) const { return peers_.at(p); }
    bool seal(unsigned p,uint64_t epoch,uint64_t cut) {
        if(!valid(p,epoch) || stage_==Stage::Blocked) return false;
        auto &s=peers_[p];
        if(s.sealed) {
            if(s.rootCut==cut) { ++counters.duplicate; return true; }
            ++counters.rejected; return false;
        }
        if(stage_==Stage::Authorized) { ++counters.rejected; return false; }
        s.sealed=true; s.rootCut=cut;
        bool all=true; for(unsigned i=0;i<count_;++i) all &= peers_[i].sealed;
        if(all) stage_=Stage::Sealed;
        return true;
    }
    // Lookup of an exact context/replay key MUST precede this call. rootCut
    // alone never permits an unknown identity after sealing (holes are unsafe).
    Admission admit(unsigned p,uint64_t epoch,bool exactExisting) {
        if(!valid(p,epoch)) return Admission::Reject;
        if(exactExisting) { ++counters.duplicate; return Admission::Existing; }
        if(peers_[p].sealed || stage_==Stage::Blocked || stage_==Stage::Authorized) {
            ++counters.rejected; return Admission::Reject;
        }
        return Admission::NewRoot;
    }
    bool observe(unsigned p,uint64_t epoch,uint64_t version,
                 uint64_t sent,uint64_t acknowledged) {
        if(!valid(p,epoch)) return false;
        auto &s=peers_[p];
        if(version<s.version || sent<s.sent || acknowledged<s.acknowledged || acknowledged>sent) {
            ++counters.rejected; return false;
        }
        const bool changed=version!=s.version || sent!=s.sent || acknowledged!=s.acknowledged;
        if(changed && stage_==Stage::Authorized) { block(); return false; }
        if(changed && s.prepared) {
            s.prepared=false; ++counters.invalidated;
            if(stage_==Stage::Prepared) stage_=Stage::Sealed;
        }
        s.version=version; s.sent=sent; s.acknowledged=acknowledged;
        return true;
    }
    bool prepare(unsigned p,uint64_t epoch,const Work &work) {
        if(!valid(p,epoch) || (stage_!=Stage::Sealed && stage_!=Stage::Prepared)) return false;
        auto &s=peers_[p];
        if(!work.empty() || s.sent!=s.acknowledged) return false;
        s.prepared=true; s.preparedVersion=s.version;
        bool all=true; for(unsigned i=0;i<count_;++i) all &= peers_[i].prepared;
        if(all) stage_=Stage::Prepared;
        return true;
    }
    bool authorize() {
        if(stage_!=Stage::Prepared) return false;
        for(unsigned i=0;i<count_;++i) {
            const auto &s=peers_[i];
            if(!s.sealed || !s.prepared || s.version!=s.preparedVersion || s.sent!=s.acknowledged) return false;
        }
        stage_=Stage::Authorized; return true;
    }
    bool closeAck(unsigned p,uint64_t epoch) {
        if(!valid(p,epoch) || stage_!=Stage::Authorized) return false;
        if(peers_[p].closeAck) ++counters.duplicate;
        peers_[p].closeAck=true;
        bool all=true; for(unsigned i=0;i<count_;++i) all &= peers_[i].closeAck;
        if(all) { stage_=Stage::Closed; counters.current=0; }
        return true;
    }
    void block() { if(stage_!=Stage::Closed) { stage_=Stage::Blocked; ++counters.blocked; } }
};
} }
#endif
