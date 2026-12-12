// Exercise the production store, not a second model of its callback semantics.
#define main ubio_program_main
#include "modules/ubiomodule/ubio_main.cc"
#undef main
#include <cassert>
int main() {
    DsmDataStore store;
    unsigned calls=0;
    std::function<void()> append;
    append=[&] {
        ++calls;
        if(calls==1000) throw std::runtime_error("UNBOUNDED_SAME_TICK_DRAIN");
        DsmDataStore::PendingDataOp next;
        next.fireTick=1; next.sequence=store.nextSequence++;
        next.delayCb=append;
        assert(store.enqueue(std::move(next)));
        store.drain(1); // reentrant dispatch must not consume successor work
    };
    DsmDataStore::PendingDataOp initial;
    initial.fireTick=1; initial.sequence=store.nextSequence++;
    initial.delayCb=append;
    assert(store.enqueue(std::move(initial)));
    store.drain(1);
    assert(calls==1 && store.pendingCount==1);
    store.drain(1);
    assert(calls==2 && store.pendingCount==1);
    std::puts("dsm_drain_liveness_test PASS");
}
