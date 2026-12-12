#include "dsm.h"
#include "configs/DsmSegment.hh"
#include "protocol/NodeAddressMap.hh"
#include <atomic>
#include <cassert>
#include <iostream>
#include <thread>
#include <new>
#include <algorithm>

template<class F> void rejects(F f) {
    bool rejected = false;
    try { f(); } catch (const std::exception &) { rejected = true; }
    assert(rejected);
}

void suite(uint64_t bytes) {
    using namespace dsm;
    cc::config::DsmBacking b0(bytes), b1(bytes);
    space s({{0, 0, bytes, reinterpret_cast<uintptr_t>(b0.data())},
             {1, 0, bytes, reinterpret_cast<uintptr_t>(b1.data())}});
    cc::glob::NodeAddressMap map(2, 1, bytes);
    for (unsigned home = 0; home < 2; ++home) {
        for (auto off : {uint64_t(0), compat_size - 1, bytes - 1}) {
            auto pa = map.buildDsmPA(1, home, off);
            assert(map.dsmOffset(pa) == off && map.homeNode(1, pa) == int(home));
            auto p = ptr::make(home, 0, off);
            platform::store_byte(static_cast<uint8_t *>(s.resolve(p, 1)), 0x5a);
            assert(platform::load_byte(static_cast<uint8_t *>(s.resolve(p, 1))) == 0x5a);
        }
    }
    rejects([&] { s.resolve(ptr::make(0, 0, bytes - 1), 2); });
    rejects([&] { s.resolve(ptr::make(0, 1, 0), 1); });
    rejects([&] { s.resolve(ptr{0}, 0); });
    rejects([&] { s.resolve(ptr::make(0, 0, 4), UINT64_MAX); });
    rejects([&] { map.buildDsmPA(0, 0, bytes); });
    if (bytes == large_size) {
        b0.data()[63] = 0x11;
        b0.data()[compat_size + 63] = 0x22;
        b0.data()[bytes - 1] = 0x33;
        assert(b0.data()[63] == 0x11 && b0.data()[compat_size + 63] == 0x22 &&
               b0.data()[bytes - 1] == 0x33);
    }
    auto end0 = ptr::make(0, 0, bytes - 64), end1 = ptr::make(1, 0, bytes - 64);
    for (unsigned i = 0; i < 64; ++i) b0.data()[bytes - 64 + i] = i;
    dsm_memcpy(s, end1, end0, 64);
    for (unsigned i = 0; i < 64; ++i) assert(b1.data()[bytes - 64 + i] == i);
    rejects([&] { dsm_memcpy(s, end1, end0, 65); });
    rejects([&] { dsm_memcpy(s, end0, end0, 64); });

    allocator a(s); a.initialize();
    auto x = a.alloc(256, 0), y = a.alloc(512, 0), z = a.alloc(256, 0);
    a.free(y); a.free(x);
    auto merged = a.alloc(768, 0); assert(merged.bits == x.bits);
    a.free(merged); a.free(z);
    rejects([&] { a.free(z); });
    rejects([&] { a.alloc(UINT64_MAX); });
    auto big = a.alloc(bytes - 4352, 0); assert(big);
    auto other = a.alloc(1024); assert(other.home() == 1);
    a.free(big); a.free(other);

    // Repeated churn must coalesce back to the initial free block.
    std::vector<ptr> churn;
    for (unsigned i = 0; i < 256; ++i) {
        auto b = a.alloc(64 + (i % 5) * 64, 0);
        assert(b);
        churn.push_back(b);
    }
    for (unsigned i = 0; i < churn.size(); i += 2) a.free(churn[i]);
    for (unsigned i = 1; i < churn.size(); i += 2) a.free(churn[i]);
    auto rejoin = a.alloc(256 * 64 + 512, 0);
    assert(rejoin && rejoin.bits == x.bits);
    a.free(rejoin);

    // Cross-home copy in both directions, outside the allocator arena.
    for (unsigned i = 0; i < 128; ++i) b1.data()[512 + i] = uint8_t(0xa0 + i);
    dsm_memcpy(s, ptr::make(0, 0, 512), ptr::make(1, 0, 512), 128);
    for (unsigned i = 0; i < 128; ++i) assert(b0.data()[512 + i] == uint8_t(0xa0 + i));
    for (unsigned i = 0; i < 128; ++i) b0.data()[768 + i] = uint8_t(0x30 + i);
    dsm_memcpy(s, ptr::make(1, 0, 768), ptr::make(0, 0, 768), 128);
    for (unsigned i = 0; i < 128; ++i) assert(b1.data()[768 + i] == uint8_t(0x30 + i));

    mcs_lock lock;
    rwlock rw;
    barrier bar(4);
    uint64_t count = 0, write_count = 0;
    std::atomic<unsigned> in_writer{0}, in_reader{0};
    std::vector<ptr> nodes;
    for (unsigned t = 0; t < 4; ++t) {
        nodes.push_back(a.alloc(sizeof(mcs_node), t % 2));
        platform::initialize(&s.at<mcs_node>(nodes.back()));
    }
    uint64_t observed[4]{};
    std::vector<std::thread> threads;
    for (unsigned t = 0; t < 4; ++t) threads.emplace_back([&, t] {
        uint64_t sense = 0;
        for (unsigned i = 0; i < 50000; ++i) {
            lock.lock(s, nodes[t]); ++count; lock.unlock(s, nodes[t]);
            if (t & 1) {
                rw.write_lock(); assert(in_writer.fetch_add(1) == 0);
                assert(in_reader == 0); ++write_count;
                assert(in_writer.fetch_sub(1) == 1); rw.write_unlock();
            } else {
                rw.read_lock(); ++in_reader; assert(in_writer == 0);
                --in_reader; rw.read_unlock();
            }
            if (i < 2000) {
                observed[t] = i;
                bar.wait(sense);
                for (auto v : observed) assert(v == i);
                bar.wait(sense);
                auto p = a.alloc(64 + (i % 7) * 64, t % 2); assert(p); a.free(p);
            }
        }
    });
    for (auto &t : threads) t.join();
    assert(count == 200000 && write_count == 100000);
    for (auto p : nodes) a.free(p);
    std::cout << "PASS segment=" << bytes
              << " boundary/memcpy/allocator/coalescing MCS=200000 RW=200000"
                 " barrier=2000rounds\n";
}

void queue_test(unsigned producers, unsigned consumers, unsigned per_producer) {
    using namespace dsm;
    mpsc_ring<64, 4> q;
    q.head = q.tail = UINT64_MAX - 31; // actual 64-bit counter overflow
    for (unsigned i = 1; i <= 64; ++i)
        assert(q.try_push({0, i, i}) == admission::accepted);
    assert(q.try_push({0, 65, 65}) == admission::full);
    assert(q.try_push({0, 64, 64}) == admission::duplicate);
    message m;
    for (unsigned i = 1; i <= 64; ++i) { assert(q.try_pop(m)); assert(m.sequence == i); }
    assert(q.try_push({0, 1, 1}) == admission::duplicate);
    assert(q.try_push({0, 66, 66}) == admission::out_of_order);
    assert(q.try_push({4, 1, 1}) == admission::invalid);
    q.last[0] = 0; // quiescent new producer epoch for stress
    const unsigned total = producers * per_producer;
    std::vector<std::atomic<unsigned>> seen(total);
    for (auto &v : seen) v = 0;
    std::atomic<unsigned> consumed{0};
    std::vector<std::thread> ts;
    for (unsigned p = 0; p < producers; ++p) ts.emplace_back([&, p] {
        for (unsigned i = 1; i <= per_producer; ++i) {
            message v{p, i, (uint64_t(p) << 32) ^ i ^ 0xdeadbeef};
            admission r;
            do { r = q.try_push(v); } while (r == admission::full || r == admission::busy);
            assert(r == admission::accepted);
            do { r = q.try_push(v); } while (r == admission::busy);
            assert(r == admission::duplicate);
        }
    });
    for (unsigned c = 0; c < consumers; ++c) ts.emplace_back([&] {
        message v;
        while (consumed < total) {
            if (!q.try_pop(v)) { std::this_thread::yield(); continue; }
            assert(v.producer < producers && v.sequence && v.sequence <= per_producer);
            assert(v.value == ((v.producer << 32) ^ v.sequence ^ 0xdeadbeef));
            assert(seen[v.producer * per_producer + v.sequence - 1].fetch_add(1) == 0);
            ++consumed;
        }
    });
    for (auto &t : ts) t.join();
    for (auto &v : seen) assert(v == 1);
    assert(!q.try_pop(m));
    std::cout << "PASS queue producers=" << producers << " consumers=" << consumers
              << " unique=" << total << " duplicate/full/wrap64/payload\n";
}
void layout_test() {
    using namespace dsm;
    for (auto topo : {std::pair<unsigned, unsigned>{2, 1},
                      std::pair<unsigned, unsigned>{2, 2},
                      std::pair<unsigned, unsigned>{8, 1}}) {
        for (auto bytes : {compat_size, large_size}) {
            const unsigned nodes = topo.first, sockets = topo.second;
            const auto base = platform::se_base(nodes, sockets, bytes);
            assert(base % 64 == 0);
            cc::glob::NodeAddressMap map(int(nodes), int(sockets), bytes);
            std::vector<std::pair<uintptr_t, uintptr_t>> ranges;
            for (unsigned h = 0; h < nodes; ++h) {
                for (unsigned sock = 0; sock < sockets; ++sock) {
                    auto seg = platform::se_segment(h, sock, nodes, sockets, bytes);
                    assert(seg.home == h && seg.socket == sock && seg.length == bytes);
                    assert(seg.base == base + (uint64_t(h) * sockets + sock) * bytes);
                    assert(seg.contains(ptr::make(h, sock, bytes - 1), 1));
                    ranges.emplace_back(seg.base, seg.base + bytes);
                    auto pa = map.buildDsmPA(0, int(h), bytes - 1, int(sock));
                    assert(map.dsmOffset(pa) == bytes - 1);
                    assert(map.homeNode(0, pa) == int(h));
                    assert(map.homeSocket(0, pa) == int(sock));
                }
            }
            std::sort(ranges.begin(), ranges.end());
            for (size_t i = 1; i < ranges.size(); ++i)
                assert(ranges[i - 1].second <= ranges[i].first);
            assert(ranges.back().second <= (1ULL << 48));
            rejects([&] { (void)platform::se_base(nodes, sockets, bytes - 1); });
            rejects([&] { (void)platform::se_segment(nodes, 0, nodes, sockets, bytes); });
            rejects([&] { (void)map.buildDsmPA(0, int(nodes), 0, 0); });
            rejects([&] { (void)map.buildDsmPA(0, 0, 0, int(sockets)); });
        }
    }
    std::cout << "PASS layout 2n1s/2n2s/8n1s x 128MiB/2GiB\n";
}

template<size_t Cap> void queue_capacity_test() {
    using namespace dsm;
    static_assert(Cap >= 2, "capacity");
    mpsc_ring<Cap, 2> q;
    for (size_t i = 1; i <= Cap; ++i)
        assert(q.try_push({0, i, i}) == admission::accepted);
    assert(q.try_push({0, Cap + 1, 0}) == admission::full);
    assert(q.try_push({0, Cap, 0}) == admission::duplicate);
    message m{};
    for (size_t i = 1; i <= Cap; ++i) {
        assert(q.try_pop(m) && m.sequence == i && m.value == i);
    }
    assert(!q.try_pop(m));
    q.head = q.tail = UINT64_MAX - Cap + 1; // 64-bit counter wrap at this size
    for (size_t i = 1; i <= Cap; ++i)
        assert(q.try_push({1, i, i}) == admission::accepted);
    assert(q.try_push({1, Cap + 1, 0}) == admission::full);
    for (size_t i = 1; i <= Cap; ++i) assert(q.try_pop(m) && m.sequence == i);
    std::cout << "PASS queue capacity=" << Cap << " full/duplicate/wrap64\n";
}

int main() {
    layout_test();
    queue_capacity_test<8>(); queue_capacity_test<64>(); queue_capacity_test<1024>();
    suite(dsm::compat_size); suite(dsm::large_size);
    queue_test(4, 1, 250000); queue_test(1, 4, 100000); queue_test(4, 4, 25000);
    std::cout << "DSM UNIT PASS\n";
    return 0;
}
