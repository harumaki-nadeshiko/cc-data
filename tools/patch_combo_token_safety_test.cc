#include "protocol/AtomicReservation.hh"
#include <cassert>
#include <iostream>
#include <set>
using namespace cc::glob;
int main()
{
    AtomicReservation reservations;
    const MonitorId monitor{3,7,9};
    const AtomicKey oldLl{{101,0,0},4}, newLl{{101,0,0},8};
    assert(reservations.acquire(oldLl));
    auto old=reservations.reserve(64,oldLl.stream,2,10,monitor,oldLl);
    assert(old.id);
    assert(reservations.cancel(oldLl,monitor,old.id,old.epoch).id==old.id);
    assert(reservations.acquire(newLl));
    auto fresh=reservations.reserve(64,newLl.stream,3,20,monitor,newLl);
    assert(fresh.id && fresh.id!=old.id);
    // A delayed release of the consumed LL must not cancel the younger LL.
    assert(!reservations.cancel(oldLl,monitor,old.id,old.epoch).id);
    assert(reservations.occupancy()==1);
    assert(!reservations.consume(64,newLl.stream,old.id,old.epoch,monitor).valid);
    assert(reservations.consume(64,newLl.stream,fresh.id,fresh.epoch,monitor).valid);
    assert(!reservations.consume(64,newLl.stream,fresh.id,fresh.epoch,monitor).valid);
    // Revoke-before-response: exact token/epoch tombstone suppresses late LL.
    assert(reservations.acquire(newLl));
    auto late=reservations.reserve(64,newLl.stream,4,30,monitor,newLl);
    auto revoked=reservations.revoke(64);
    assert(revoked.size()==1 && revoked.front().id==late.id);
    std::set<std::pair<uint64_t,uint64_t>> tombstones;
    tombstones.insert({late.id,late.epoch});
    assert(!tombstones.erase({old.id,old.epoch}));
    assert(tombstones.erase({late.id,late.epoch}));
    assert(!reservations.consume(64,newLl.stream,late.id,late.epoch,monitor).valid);
    assert(reservations.occupancy()==0 && tombstones.empty());
    std::cout << "patch_combo_token_safety_test PASS (owner cancel, stale release, late revoke)\n";
}
