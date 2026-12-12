#include <cassert>
#include <cstdlib>
#include <vector>
#include "sim/barrier_mask.hh"
#include "sim/sync_wait.hh"
#include "cpu/thread_context.hh"
#include "mem/ruby/system/SERequestContract.hh"
#include "mem/ruby/system/SEEvidencePair.hh"
#include "mem/ruby/system/LocalReservation.hh"
using namespace gem5;
int main() {
    uint32_t wire;
    assert(normalizeBarrierMask(3,2,true,wire) && wire==15);
    assert(normalizeBarrierMask(2,2,true,wire) && wire==12);
    assert(normalizeBarrierMask(1,2,true,wire) && wire==3);
    assert(normalizeBarrierMask(0x80000003,2,true,wire) && wire==0x8000000f);
    assert(normalizeBarrierMask(3,2,false,wire) && wire==3);
    assert(normalizeBarrierMask(5,2,true,wire) && wire==0x33);
    assert(!normalizeBarrierMask(0x8000,2,true,wire));
    assert(!normalizeBarrierMask(0x10000,1,true,wire));
    assert(!normalizeBarrierMask(0x80000000,1,true,wire));
    setenv("M1_BARRIER_MASK_KIND","node",1);
    SyncWaitManager manager;
    ThreadContext a,b;
    std::vector<unsigned> arrivals;
    for(int s=0;s<2;++s) {
        manager.registerSocket(s,2+s);
        manager.registerSocketFn(s,[&](uint32_t m,uint32_t bit,uint32_t seq) {
            assert(m==15); arrivals.push_back(bit); assert(seq<2);
        });
    }
    assert(manager.barrierArrive(&a,1,1)<0);
    manager.barrierArrive(&a,3,2); assert(arrivals.empty());
    manager.barrierArrive(&b,3,2);
    assert((arrivals==std::vector<unsigned>{2,3}));
    manager.releaseBarrier(15,0); assert(a.activations==1 && b.activations==1);
    manager.releaseBarrier(15,1);
    manager.barrierArrive(&a,3,2); assert(a.activations==1);
    manager.barrierArrive(&b,3,2); assert(a.activations==2 && b.activations==2);
    using namespace gem5::ruby;
    for(unsigned bits=0;bits<128;++bits)
        assert(seSCReadGate(bits&1,bits&2,bits&4,bits&8,bits&16,bits&32,bits&64)==(bits==63));
    assert(sePreserveLocalRead(true,true,false,false,false,false,false,false));
    assert(!sePreserveLocalRead(true,true,false,false,false,false,true,false));
    assert(!sePreserveLocalRead(true,true,true,false,false,false,false,false));
    assert(!sePreserveLocalRead(false,true,false,false,false,false,false,false));
    SEEvidencePair pair;
    assert(!pair.invalidate(64,0,1));
    pair.begin(64,0,2);
    assert(!pair.invalidate(64,0,1)); assert(!pair.invalidate(128,0,3));
    assert(!pair.invalidate(64,1,3)); assert(pair.invalidate(64,0,3));
    assert(!pair.invalidate(64,0,4)); assert(!pair.consume(64,1));
    assert(pair.consume(64,0)); assert(!pair.consume(64,0));
    pair.begin(128,0,5); pair.clear(); assert(!pair.consume(128,0));
    LocalReservation reservation;
    // Cold response before cache allocation; a later fill preserves the claim.
    reservation.establish(64,0,1,10);
    assert(reservation.matches(64,0,1));
    assert(!reservation.matches(64,1,1));
    assert(!reservation.matches(64,0,2));
    // A real invalidation before fill must not resurrect the reservation.
    reservation.invalidate(64); assert(!reservation.matches(64,0,1));
    reservation.establish(128,0,1,11);
    reservation.invalidate(64); assert(reservation.matches(128,0,1));
    reservation.clear(); assert(!reservation.matches(128,0,1));
}
