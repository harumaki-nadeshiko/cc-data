#include "dsm.h"
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <new>
#include <vector>

// Integration smoke for the DSM runtime.  All geometry is supplied by the
// launcher so a single ELF covers every covered topology/segment combination.
struct params {
    unsigned node;
    unsigned cpu;
    uint64_t bytes;
    unsigned nodes;
    unsigned sockets;
    unsigned capacity;
    unsigned producers;
    uint64_t messages;
    uint64_t rounds;
};

constexpr unsigned max_producers = 4;

template<size_t Cap, size_t Prods> struct alignas(64) shared_state_t {
    dsm::mcs_lock lock;
    dsm::rwlock rw;
    dsm::barrier barrier;
    dsm::mpsc_ring<Cap, Prods> queue;
    // Hot counters live on private lines: the 8-node topology exercises
    // enough recall pressure that co-located plain writes are not safe.
    alignas(64) uint64_t count = 0;
    alignas(64) uint64_t writes = 0;
    alignas(64) uint64_t popped = 0;
    alignas(64) uint64_t per_producer[Prods]{};
    explicit shared_state_t(uint64_t participants) : barrier(participants) {}
};

static uint64_t message_value(unsigned producer, uint64_t sequence) {
    return (uint64_t(producer) << 32) ^ sequence ^ 0xdeadbeefULL;
}

template<size_t Cap, size_t Prods> int run_impl(const params &p, dsm::space &s,
                                                dsm::allocator &alloc) {
    using namespace dsm;
    assert(uint64_t(p.nodes) * p.producers == Prods);
    auto &ready = s.at<uint64_t>(ptr::make(0, 0, 0));
    auto &state = s.at<shared_state_t<Cap, Prods>>(ptr::make(0, 0, 64));
    if (p.node == 0) {
        platform::initialize(&state, uint64_t(p.nodes));
        alloc.initialize();
        platform::store(&ready, 1);
    } else {
        while (!platform::load(&ready)) platform::relax();
    }
    assert(state.barrier.participants == p.nodes);
    const uint64_t planes = uint64_t(p.nodes) * p.sockets;

    // Every plane must reject the same three overflow/range probes.
    unsigned rejected = 0;
    for (unsigned h = 0; h < p.nodes; ++h) {
        for (unsigned sock = 0; sock < p.sockets; ++sock) {
            const auto &pl = s.plane(h, sock);
            rejected += !pl.contains(ptr::make(h, sock, p.bytes - 1), 2);
            rejected += !pl.contains(ptr::make(h, sock, p.bytes), 1);
            rejected += !pl.contains(ptr::make(h, sock, 0), UINT64_MAX);
        }
    }
    assert(rejected == 3 * planes);

    // One exclusive MCS node per home socket, plus one owned block per plane.
    ptr mcs[2], owned[2];
    for (unsigned sock = 0; sock < p.sockets; ++sock) {
        mcs[sock] = alloc.alloc(sizeof(dsm::mcs_node), p.node, sock);
        assert(mcs[sock]);
        platform::initialize(&s.at<dsm::mcs_node>(mcs[sock]));
        owned[sock] = alloc.alloc(256, p.node, sock);
        assert(owned[sock]);
        auto *op = static_cast<uint8_t *>(s.resolve(owned[sock], 256));
        for (unsigned i = 0; i < 256; ++i)
            platform::store_byte(op + i, uint8_t(p.node * 7 + sock * 3 + i));
        for (unsigned i = 0; i < 256; ++i)
            assert(platform::load_byte(op + i) == uint8_t(p.node * 7 + sock * 3 + i));
    }

    uint64_t sense = 0;
    // All per-caller MCS nodes must be initialized before any remote unlock
    // can publish into them.
    state.barrier.wait(sense);
    std::printf("DSM READY node=%u\n", p.node);

    // One-time allocator churn/coalescing pass on the caller's home plane.
    ptr churn[8];
    for (unsigned i = 0; i < 8; ++i) {
        churn[i] = alloc.alloc(64 * (i + 1), p.node, 0);
        assert(churn[i]);
    }
    for (unsigned i = 0; i < 8; i += 2) alloc.free(churn[i]);
    for (unsigned i = 1; i < 8; i += 2) alloc.free(churn[i]);
    auto rejoin = alloc.alloc(512, p.node, 0);
    assert(rejoin);
    alloc.free(rejoin);

    constexpr unsigned copy_bytes = 16;
    ptr src{};
    if (p.node == 0) {
        src = alloc.alloc(copy_bytes, 0, 0);
        assert(src);
    }
    uint64_t memcpy_bytes = 0;
    for (uint64_t round = 1; round <= p.rounds; ++round) {
        const unsigned sock = unsigned((round - 1) % p.sockets);
        std::printf("DSM ROUND node=%u round=%llu\n", p.node, (unsigned long long)round);
        state.lock.lock(s, mcs[sock]);
        ++state.count;
        state.lock.unlock(s, mcs[sock]);
        state.rw.write_lock();
        ++state.writes;
        state.rw.write_unlock();
        state.barrier.wait(sense);
        state.rw.read_lock();
        assert(state.writes == uint64_t(p.nodes) * round);
        state.rw.read_unlock();
        assert(state.count == uint64_t(p.nodes) * round);
        const uint64_t counted = state.count, written = state.writes;

        const unsigned target = unsigned((round - 1) % planes);
        const unsigned tn = target / p.sockets;
        const unsigned ts = target % p.sockets;
        if (p.node == 0) {
            auto *payload = static_cast<uint8_t *>(s.resolve(src, copy_bytes));
            for (unsigned i = 0; i < copy_bytes; ++i)
                platform::store_byte(payload + i, uint8_t(round * 11 + i));
            // Distinct low/high sentinels detect an address-mask alias.
            platform::store(&s.at<uint64_t>(ptr::make(tn, ts, 1024)), round + 1000);
            if (p.bytes == dsm::large_size)
                platform::store(&s.at<uint64_t>(
                                    ptr::make(tn, ts, dsm::compat_size + 1024)),
                                round + 2000);
            dsm::dsm_memcpy(s, ptr::make(tn, ts, p.bytes - copy_bytes), src, copy_bytes);
            memcpy_bytes += copy_bytes;
        }
        state.barrier.wait(sense);
        if (p.node == tn) {
            auto *tp = static_cast<uint8_t *>(
                s.resolve(ptr::make(tn, ts, p.bytes - copy_bytes), copy_bytes));
            for (unsigned i = 0; i < copy_bytes; ++i)
                assert(platform::load_byte(tp + i) == uint8_t(round * 11 + i));
            assert(platform::load_byte(tp + copy_bytes - 1) ==
                   uint8_t(round * 11 + copy_bytes - 1));
            assert(platform::load(&s.at<uint64_t>(ptr::make(tn, ts, 1024))) == round + 1000);
            if (p.bytes == dsm::large_size)
                assert(platform::load(&s.at<uint64_t>(
                           ptr::make(tn, ts, dsm::compat_size + 1024))) == round + 2000);
        }
        std::printf("DSM VALUES node=%u round=%llu count=%llu writes=%llu\n", p.node,
                    (unsigned long long)round, (unsigned long long)counted,
                    (unsigned long long)written);
    }
    state.barrier.wait(sense);
    assert(state.count == uint64_t(p.nodes) * p.rounds);
    assert(state.writes == uint64_t(p.nodes) * p.rounds);
    if (p.node == 0) alloc.free(src);
    for (unsigned sock = 0; sock < p.sockets; ++sock) {
        alloc.free(mcs[sock]);
        alloc.free(owned[sock]);
    }

    // Queue stress: every node owns `producers` identities; identities are
    // globally unique so each per-producer sequence has a single ordered source.
    // Chunks are pushed completely, then drained, so a bounded queue never
    // turns admission into an unbounded spin under the SE token LL model.
    std::printf("DSM QUEUE BEGIN node=%u messages=%llu total_producers=%llu\n",
                p.node, (unsigned long long)p.messages,
                (unsigned long long)(uint64_t(p.nodes) * p.producers));
    const uint64_t total_producers = uint64_t(p.nodes) * p.producers;
    assert(total_producers <= 32);
    uint64_t want_count[32]{}, prefix[32]{};
    const uint64_t base = p.messages / total_producers;
    const uint64_t remainder = p.messages % total_producers;
    for (uint64_t pid = 0; pid < total_producers; ++pid) {
        want_count[pid] = base + (pid < remainder ? 1 : 0);
        prefix[pid] = pid ? prefix[pid - 1] + want_count[pid - 1] : 0;
    }
    auto consume = [&](const message &m) {
        assert(m.producer < total_producers);
        assert(m.sequence >= 1 && m.sequence <= want_count[m.producer]);
        assert(m.value == message_value(unsigned(m.producer), m.sequence));
        platform::fetch_add(&state.per_producer[m.producer], 1);
        platform::fetch_add(&state.popped, 1);
    };
    const uint64_t chunks = (p.messages + p.capacity - 1) / p.capacity;
    for (uint64_t chunk = 0; chunk < chunks; ++chunk) {
        const uint64_t cs = chunk * p.capacity;
        const uint64_t ce = cs + p.capacity < p.messages ? cs + p.capacity : p.messages;
        for (unsigned local = 0; local < p.producers; ++local) {
            const unsigned pid = p.node * p.producers + local;
            const uint64_t lo = cs > prefix[pid] ? cs : prefix[pid];
            const uint64_t end = prefix[pid] + want_count[pid];
            const uint64_t hi = ce < end ? ce : end;
            for (uint64_t k = lo; k < hi; ++k) {
                const uint64_t seq = k - prefix[pid] + 1;
                message v{pid, seq, message_value(pid, seq)};
                for (;;) {
                    auto r = state.queue.try_push(v);
                    if (r == admission::accepted) break;
                    assert(r == admission::busy && "chunk push must fit capacity");
                    platform::relax();
                }
                if (seq == 1 || seq == want_count[pid]) {
                    admission r;
                    do {
                        r = state.queue.try_push(v);
                        if (r == admission::busy) platform::relax();
                    } while (r == admission::busy);
                    assert(r == admission::duplicate);
                }
            }
        }
        // Node 0 probes exact-full admission when a full chunk is followed by
        // more messages of producer 0.
        if (p.node == 0 && ce - cs == p.capacity && prefix[0] + want_count[0] > ce) {
            const uint64_t seq = ce - prefix[0] + 1;
            message v{0, seq, message_value(0, seq)};
            admission r;
            do {
                r = state.queue.try_push(v);
                if (r == admission::busy) platform::relax();
            } while (r == admission::busy);
            assert(r == admission::full);
        }
        state.barrier.wait(sense);
        while (platform::load(&state.popped) < ce) {
            message m{};
            if (state.queue.try_pop(m))
                consume(m);
            else
                platform::relax();
        }
        state.barrier.wait(sense);
    }
    for (uint64_t pid = 0; pid < total_producers; ++pid) {
        assert(platform::load(&state.per_producer[pid]) == want_count[pid]);
    }
    assert(platform::load(&state.popped) == p.messages);
    std::printf("DSM QUEUE DONE node=%u popped=%llu\n", p.node,
                (unsigned long long)platform::load(&state.popped));
    state.barrier.wait(sense);
    platform::completion();

    std::printf("DSM CHECKS node=%u rejected=%u memcpy_bytes=%llu planes=%llu last_byte_ok=1\n",
                p.node, rejected, (unsigned long long)memcpy_bytes,
                (unsigned long long)planes);
    std::printf("DSM SMOKE PASS node=%u bytes=%llu nodes=%u sockets=%u capacity=%u "
                "producers=%u messages=%llu rounds=%llu count=%llu writes=%llu "
                "popped=%llu rejected=%u barrier=%llu memcpy=%llu boundary=%llu\n",
                p.node, (unsigned long long)p.bytes, p.nodes, p.sockets, p.capacity,
                p.producers, (unsigned long long)p.messages,
                (unsigned long long)p.rounds,
                (unsigned long long)(uint64_t(p.nodes) * p.rounds),
                (unsigned long long)(uint64_t(p.nodes) * p.rounds),
                (unsigned long long)p.messages, rejected,
                (unsigned long long)(2 * p.rounds + 2 * ((p.messages + p.capacity - 1) / p.capacity) + 3),
                (unsigned long long)memcpy_bytes, (unsigned long long)(p.bytes - 16));
    return 0;
}

template<size_t Cap> int dispatch_producers(const params &p, dsm::space &s,
                                            dsm::allocator &alloc) {
    const uint64_t total = uint64_t(p.nodes) * p.producers;
    switch (total) {
      case 1: return run_impl<Cap, 1>(p, s, alloc);
      case 2: return run_impl<Cap, 2>(p, s, alloc);
      case 4: return run_impl<Cap, 4>(p, s, alloc);
      case 8: return run_impl<Cap, 8>(p, s, alloc);
      case 16: return run_impl<Cap, 16>(p, s, alloc);
      case 32: return run_impl<Cap, 32>(p, s, alloc);
      default: std::fprintf(stderr, "unsupported producer total %llu\n",
                            (unsigned long long)total); return 2;
    }
}

int main(int argc, char **argv) {
    assert(argc == 10);
    params p{};
    p.node = unsigned(std::strtoul(argv[1], nullptr, 10));
    p.cpu = unsigned(std::strtoul(argv[2], nullptr, 10));
    p.bytes = std::strtoull(argv[3], nullptr, 10);
    p.nodes = unsigned(std::strtoul(argv[4], nullptr, 10));
    p.sockets = unsigned(std::strtoul(argv[5], nullptr, 10));
    p.capacity = unsigned(std::strtoul(argv[6], nullptr, 10));
    p.producers = unsigned(std::strtoul(argv[7], nullptr, 10));
    p.messages = std::strtoull(argv[8], nullptr, 10);
    p.rounds = std::strtoull(argv[9], nullptr, 10);
    if (p.cpu != 0) return 0;
    if (p.nodes < 1 || p.nodes > 8 || p.sockets < 1 || p.sockets > 2 ||
        p.nodes * p.sockets > 32 || p.node >= p.nodes)
        return 2;
    if (p.bytes != dsm::compat_size && p.bytes != dsm::large_size) return 2;
    if (p.capacity != 8 && p.capacity != 64 && p.capacity != 1024) return 2;
    if (p.producers < 1 || p.producers > max_producers) return 2;
    if (!p.messages || !p.rounds || p.rounds > 2000) return 2;
    std::setvbuf(stdout, nullptr, _IONBF, 0);
    std::printf("DSM BEGIN node=%u nodes=%u sockets=%u capacity=%u producers=%u "
                "messages=%llu rounds=%llu\n",
                p.node, p.nodes, p.sockets, p.capacity, p.producers,
                (unsigned long long)p.messages, (unsigned long long)p.rounds);

    std::vector<dsm::segment> segments;
    for (unsigned h = 0; h < p.nodes; ++h)
        for (unsigned sock = 0; sock < p.sockets; ++sock)
            segments.push_back(dsm::platform::se_segment(h, sock, p.nodes,
                                                         p.sockets, p.bytes));
    dsm::space s(std::move(segments));
    // Shared objects live in the first 64 KiB of every plane; arenas start after.
    dsm::allocator alloc(s, 65536);
    switch (p.capacity) {
      case 8: return dispatch_producers<8>(p, s, alloc);
      case 64: return dispatch_producers<64>(p, s, alloc);
      case 1024: return dispatch_producers<1024>(p, s, alloc);
    }
    return 2;
}
