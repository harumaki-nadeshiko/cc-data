#include "protocol/BoundedQuiesce.hh"
#include "protocol/QuiesceIdentity.hh"
#include <cassert>
#include <iostream>
using Q=cc::quiesce::Coordinator;
int main() {
    using L=cc::quiesce::IdentityLedger<2,2>;
    L ledger(17,2,1);
    L::Key a{17,1,3,64,0,0,1},b{17,2,4,64,0,0,1},c{17,3,5,64,0,0,1};
    assert(ledger.admit(a)==L::Result::Accepted);
    assert(ledger.admit(b)==L::Result::Accepted);
    assert(ledger.admit(c)==L::Result::Full);
    assert(ledger.seal(17,0,0));
    assert(ledger.admit(a)==L::Result::Existing); // replay before capacity/gate
    auto wrong=a; ++wrong.epoch;
    assert(ledger.admit(wrong)==L::Result::Sealed);
    assert(!ledger.retire(a,true));
    assert(ledger.terminal(a) && !ledger.retire(a,false));
    assert(ledger.retire(a,true));
    assert(ledger.admit(a)==L::Result::Sealed); // retired late cannot resurrect
    for(unsigned gen=18;gen<100018;++gen) assert(!ledger.seal(gen,0,0));
    assert(ledger.stats.peak==2 && ledger.stats.current==1);
    Q q(2,17); Q::Work empty;
    assert(q.admit(0,17,false)==Q::Admission::NewRoot);
    assert(q.seal(0,17,4));
    assert(q.admit(0,17,false)==Q::Admission::Reject);
    assert(q.admit(0,17,true)==Q::Admission::Existing);
    assert(!q.prepare(0,17,empty));
    for(unsigned i=18;i<100018;++i) assert(!q.seal(0,i,4));
    assert(q.counters.current==2 && q.counters.peak==2);
    assert(q.seal(0,17,4) && !q.seal(0,17,5));
    assert(q.seal(1,17,8));
    assert(q.observe(0,17,1,10,9));
    assert(!q.prepare(0,17,empty)); // delivered-to-ZMQ is insufficient
    assert(q.observe(0,17,1,10,10));
    Q::Work pending; pending.io=1;
    assert(!q.prepare(0,17,pending));
    assert(q.prepare(0,17,empty) && q.prepare(1,17,empty));
    assert(q.observe(1,17,1,1,0)); // late output invalidates prepare
    assert(!q.authorize());
    assert(q.observe(1,17,1,1,1));
    assert(q.prepare(1,17,empty)); assert(q.authorize());
    assert(!q.closeAck(0,18)); assert(q.closeAck(0,17));
    assert(q.closeAck(0,17)); assert(q.closeAck(1,17));
    assert(q.stage()==Q::Stage::Closed && q.counters.current==0);
    Q lost(2,19); lost.block();
    assert(!lost.authorize() && lost.admit(0,19,false)==Q::Admission::Reject);
    assert(lost.admit(0,19,true)==Q::Admission::Existing);
    assert(lost.counters.peak==2);
    std::cout<<"bounded_quiesce_reference_test PASS (policy only, not integrated transport)\n";
}
