#pragma once
#include <cstdio>
#include <cstdlib>
namespace tigon_dsm {
// Use the existing SyncWaitManager/BarrierReached/BarrierRelease path.
// The guest calls sync_wait once per node after all local business work has
// joined. The runtime's barrier callback owns the cross-node rendezvous.
inline long sync_wait(unsigned long mask, unsigned long active_threads) {
#ifdef __aarch64__
    register long x0 asm("x0") = static_cast<long>(mask);
    register long x1 asm("x1") = static_cast<long>(active_threads);
    register long x8 asm("x8") = 436;
    asm volatile("svc #0" : "+r"(x0), "+r"(x1) : "r"(x8) : "memory");
    return x0;
#else
    (void)mask;
    (void)active_threads;
    return -1;
#endif
}
inline void business_end_barrier(unsigned long node, unsigned long nodes) {
    if(nodes == 0 || nodes >= 32) {
        std::fprintf(stderr,"P6 BUSINESS BARRIER node=%lu invalid_nodes=%lu\n",node,nodes);
        std::abort();
    }
    const unsigned long mask=(1UL<<nodes)-1UL;
    std::printf("P6 BUSINESS BARRIER node=%lu mask=0x%lx state=enter\n",node,mask);
    std::fflush(stdout);
    const long rc=sync_wait(mask,1);
    std::printf("P6 BUSINESS BARRIER node=%lu mask=0x%lx state=%s rc=%ld\n",
        node,mask,rc<0?"error":"released",rc);
    std::fflush(stdout);
    if(rc<0) std::abort();
    // TEST ONLY: generate a real demand after the business cutoff. The paired
    // diagnostic Home drops this PA; never enabled by the production runner.
    if(node==0 && std::getenv("P6_TEST_POST_BARRIER_READ")) {
        const char *address=std::getenv("P6_TEST_POST_BARRIER_READ");
        auto *p=reinterpret_cast<volatile unsigned long *>(std::strtoull(address,nullptr,0));
        std::printf("P6 TEST POST BARRIER READ va=%p\n",(const void*)p);std::fflush(stdout);
        const unsigned long value=*p;
        std::printf("P6 TEST UNEXPECTED READ COMPLETION value=%lu\n",value);std::fflush(stdout);
    }
}
}
