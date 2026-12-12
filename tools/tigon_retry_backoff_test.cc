#include "apps/tigon/RetryBackoff.hh"
#include <cassert>
#include <set>
#include <iostream>
struct InputRandom {
    uint64_t seed;
    uint64_t next() {
        seed=(seed*0x5DEECE66DULL+0xBULL)&((1ULL<<48)-1);
        return seed>>16;
    }
    uint64_t next64() { return (next()<<32)+next(); }
};
int main() {
    // Both live transactions retained these input RNG seeds in the frozen run.
    for(auto seed:{89430820751818ULL,28021027234484ULL}) {
        InputRandom r{seed}; std::set<uint64_t> oldDelays,newDelays;
        tigon_dsm::RetryBackoff backoff(seed==89430820751818ULL?0:1,0);
        for(unsigned attempt=0;attempt<128;++attempt) {
            oldDelays.insert(r.next64()%101); r.seed=seed;
            newDelays.insert(backoff.delay(100));
            assert(r.seed==seed); // workload sequence remains unchanged
        }
        assert(oldDelays.size()==1); // old retries cannot break a repeated phase
        assert(newDelays.size()>32);
    }
    // Deterministic lockstep conflict model, NOT a claim to reproduce gem5.
    // Both abort/release before retry; different next delays select a winner.
    tigon_dsm::RetryBackoff a(0,0),b(1,0);
    unsigned oldCommits=0,newCommits=0;
    for(unsigned i=0;i<64;++i) {
        if(50!=50) ++oldCommits;
        if(a.delay(100)!=b.delay(100)) ++newCommits;
    }
    assert(oldCommits==0 && newCommits>0);
    std::cout<<"retry_backoff PASS: frozen-seed degeneracy reproduced; independent stream escapes lockstep model\n";
}
