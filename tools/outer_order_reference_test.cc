#include "protocol/OuterOrder.hh"
#include "protocol/CoherenceMessage.hh"
#include <cassert>
#include <iostream>

using namespace cc::order;
static Stream pe(uint32_t cpu = 0, uint64_t generation = 1) {
    return Stream{73, cpu, 0, generation};
}
static Access access(Stream s, uint64_t pa, bool store = false) {
    Access a; a.stream = s; a.address = pa;
    a.load = !store; a.store = store; return a;
}
static Fence fence(Stream s, uint64_t cut,
                   Domain d = Domain::System,
                   AccessClass c = AccessClass::All) {
    Fence f; f.stream = s; f.cut = cut; f.domain = d; f.access = c; return f;
}
static Child child(ChildKind k, uint64_t id, uint16_t home = 0) {
    Child c; c.kind = k; c.id = id; c.node = home; return c;
}

static void holesAndChildren() {
    Tracker t(4); auto s = pe();
    const auto a = t.registerAccess(access(s, 64, true));
    const auto b = t.registerAccess(access(s, 128));
    auto publication = child(ChildKind::Publication, 71, 1);
    auto clear = child(ChildKind::Grant, 72, 2);
    assert(t.addChild(s, a, publication));
    assert(t.addChild(s, b, clear));
    auto f = fence(s, b); assert(t.beginFence(f));
    assert(t.markComplete(s, a) && t.markComplete(s, b));
    assert(!t.fenceReady(f)); // CPU return is not terminal ACK.
    assert(t.childComplete(s, b, clear));
    assert(t.streams().at(s).completed == 0); // second Home cannot skip hole.
    assert(t.childVisible(s, a, publication));
    assert(!t.fenceReady(f)); // visibility alone cannot release DSB.
    assert(t.childComplete(s, a, publication));
    assert(t.fenceReady(f));
    assert(t.consumeFence(f) && t.consumeFence(f));
    assert(t.childComplete(s, b, clear)); // arbitrarily late duplicate.
    assert(t.drained(s));
}
static void gatesAndParallelism() {
    Tracker t(4); auto s = pe();
    auto w = access(s, 64, true); auto r = access(s, 128);
    auto first = t.registerAccess(w);
    assert(t.registerAccess(r) == 2); // relaxed different lines run together.
    auto release = access(s, 192, true); release.release = true;
    assert(!t.canAccept(release));
    t.markComplete(s, 2); assert(!t.canAccept(release));
    t.markComplete(s, first); assert(t.canAccept(release));
    auto rel = t.registerAccess(release);
    auto acquire = access(s, 256); acquire.acquire = true;
    assert(!t.canAccept(acquire)); // RCsc STLR -> LDAR.
    t.markComplete(s, rel);
    auto acq = t.registerAccess(acquire);
    auto ack = child(ChildKind::HAInstall, 91);
    t.addChild(s, acq, ack); t.markComplete(s, acq);
    assert(!t.canAccept(w)); // acquire cumulative installation still pending.
    assert(t.canAccept(access(pe(1), 64))); // other PE never rendezvous.
    t.childComplete(s, acq, ack); assert(t.canAccept(w));
}
static void scopeAndSnapshot() {
    for (bool wide : {false, true}) {
        Tracker t(4, 8, 4, 4, wide); auto s = pe();
        auto a = access(s, 64, true); a.domain = Domain::Outer;
        auto seq = t.registerAccess(a);
        auto inner = fence(s, seq, Domain::Inner);
        assert(t.beginFence(inner));
        assert(t.fenceReady(inner) == !wide);
        auto loads = fence(s, seq, Domain::Outer, AccessClass::Loads);
        assert(t.beginFence(loads) && t.fenceReady(loads));
        auto outer = fence(s, seq, Domain::Outer);
        assert(t.beginFence(outer) && !t.fenceReady(outer));
        assert(!t.canAccept(access(s, 128)));
        assert(t.canAccept(access(pe(1), 128)));
        t.markComplete(s, seq);
        assert(t.consumeFence(inner)); assert(t.consumeFence(loads));
        assert(t.consumeFence(outer));
        auto later = t.registerAccess(access(s, 192));
        assert(later == seq + 1);
        assert(t.fenceReady(outer)); // post-cut work never joins snapshot.
    }
}
static void boundedRetryCancel() {
    Tracker t(2, 2, 1, 1); auto s = pe();
    auto a = access(s, 64); a.seq = t.registerAccess(a);
    assert(t.registerAccess(a) == a.seq); // accepted retry keeps identity.
    auto bad = a; bad.address = 128; assert(!t.registerAccess(bad));
    auto b = t.registerAccess(access(s, 128));
    assert(!t.canAccept(access(s, 192)));
    auto c = child(ChildKind::Grant, 1);
    assert(t.addChild(s, a.seq, c));
    assert(t.addChild(s, a.seq, c));
    assert(!t.addChild(s, a.seq, child(ChildKind::Grant, 2)));
    assert(t.cancel(s, a.seq));
    assert(!t.drained(s)); // squash must not discard an accepted child.
    assert(t.markComplete(s, b));
    assert(!t.canAccept(access(s, 192))); // bounded retained hole.
    t.childComplete(s, a.seq, c);
    assert(t.canAccept(access(s, 192)));
    auto f = fence(s, b); assert(t.beginFence(f));
    auto more = fence(s, b); assert(!t.beginFence(more));
    assert(t.consumeFence(f));
    assert(t.registerAccess(access(pe(0, 2), 64)) == 1);
    assert(!t.registerAccess(access(pe(2), 64))); // stream table is finite too.
}
static void latePublicationAndGenerations() {
    Tracker t(4, 2); auto s = pe();
    auto seq = t.registerAccess(access(s, 64, true));
    auto local = child(ChildKind::Control, 1);
    auto wb = child(ChildKind::Publication, 17);
    assert(t.addChild(s, seq, local));
    assert(t.markComplete(s, seq, false)); // CPU returns before TBE Final.
    assert(!t.drained(s));
    assert(t.addChild(s, seq, wb)); // exact late causal publication still binds.
    assert(t.childComplete(s, seq, local));
    assert(t.seal(s, seq));
    assert(!t.drained(s));
    t.childComplete(s, seq, wb); assert(t.drained(s));
    for (uint64_t generation = 2; generation != 100002; ++generation) {
        assert(t.retireStream(pe(0, generation - 1))); // explicit Home ACK proof.
        const auto stream = pe(0, generation);
        assert(t.registerAccess(access(stream, 64)) == 1);
        t.markComplete(stream, 1);
    }
    assert(!t.registerAccess(access(s, 64))); // stale generation cannot revive.
    assert(t.streams().size() <= 2);
    Tracker waiting(4, 1);
    auto first = waiting.registerAccess(access(pe(), 64));
    waiting.markComplete(pe(), first);
    assert(waiting.registerAccess(access(pe(0, 2), 64)) == 0);
    // Delayed/lost Home housekeeping confirmation keeps the old identity live.
    assert(waiting.streams().count(pe()));
    assert(waiting.retireStream(pe()));
    assert(waiting.registerAccess(access(pe(0, 2), 64)) == 1);
}
static void routedResultAckHoles() {
    std::map<std::pair<int, int>, ResultWatermark> homes;
    auto &a = homes[{0, 0}]; auto &b = homes[{1, 1}];
    assert(a.receive(2) && a.received() == 0);
    assert(a.confirm(0) && !a.covers(2));
    assert(b.receive(1) && b.confirm(1) && b.covers(1));
    assert(!a.covers(1)); // same reqId at another Home is independent.
    assert(a.receive(1) && a.received() == 2);
    assert(!a.confirm(3));
    assert(a.confirm(2) && a.covers(1) && a.covers(2));
    assert(a.confirm(1) && a.covers(2)); // delayed ACK cannot regress proof.
    assert(!a.receive(100)); // finite result replay window.
}
static void failureOrderAndLdSuccessors() {
    Tracker t; auto s = pe();
    auto cas = access(s, 64, true); cas.load = true;
    cas.acquire = cas.release = true;
    auto seq = t.registerAccess(cas);
    assert(t.refineAtomic(s, seq, false, false, false));
    const auto *failed = t.find(s, seq);
    assert(failed && failed->access.load && !failed->access.store &&
           !failed->access.acquire && !failed->access.release);
    auto ld = fence(s, seq, Domain::System, AccessClass::Loads);
    assert(t.beginFence(ld));
    assert(!t.canAccept(access(s, 128, true))); // LD blocks younger stores too.
    t.markComplete(s, seq); assert(t.consumeFence(ld));
    cas.acquire = true; cas.release = false;
    seq = t.registerAccess(cas);
    assert(t.refineAtomic(s, seq, false, true, false));
    assert(t.find(s, seq)->access.acquire && !t.find(s, seq)->access.store);
}
int main() {
    holesAndChildren(); gatesAndParallelism(); scopeAndSnapshot();
    boundedRetryCancel();
    latePublicationAndGenerations();
    routedResultAckHoles();
    failureOrderAndLdSuccessors();
    assert(unsigned(cc::glob::CoherenceMessageType::OuterFenceReq) == 42);
    assert(cc::glob::UBOuterFenceReqBody{}.version == 1);
    std::cout << "outer_order_reference_test PASS\n";
}
