#pragma once
#include "../dsm/dsm.h"
#include <chrono>
#include <cstring>
#include <fcntl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <thread>
#include <unistd.h>

namespace p5 {
constexpr unsigned max_nodes = 8, workers = 2;
constexpr uint64_t magic = 0x503544534d000001ULL;
enum class Op : uint64_t { prepare = 1, commit, rollback };
struct Request {
    uint64_t epoch, tx, coordinator, lane, request_id;
    Op op;
    uint64_t pairs, key, delta;
};
struct Response {
    uint64_t request_id = 0, tx = 0, status = 0, data_sql = 0;
    int64_t reads[4]{};
    char error[256]{};
};
struct alignas(64) Mailbox { Request request{}; Response response{}; };
using Ring = dsm::mpsc_ring<64, max_nodes * workers>;
struct alignas(64) Plane {
    uint64_t ready = 0, epoch = 0, nodes = 0;
    Ring requests[workers], responses[workers];
    Mailbox boxes[workers][max_nodes];
};
template<class T> void publish(T *dst, const T &value) {
    auto *d = reinterpret_cast<uint8_t *>(dst);
    auto *s = reinterpret_cast<const uint8_t *>(&value);
    for (size_t i = 0; i < sizeof(T); ++i) dsm::platform::store_byte(d + i, s[i]);
}
template<class T> T copy(const T *src) {
    T result;
    auto *d = reinterpret_cast<uint8_t *>(&result);
    auto *s = reinterpret_cast<const uint8_t *>(src);
    for (size_t i = 0; i < sizeof(T); ++i) d[i] = dsm::platform::load_byte(s + i);
    return result;
}
inline auto deadline() { return std::chrono::steady_clock::now() + std::chrono::seconds(90); }
inline void backoff() { std::this_thread::sleep_for(std::chrono::microseconds(50)); }
class Transport {
    std::vector<void *> maps_;
    std::vector<dsm::segment> segments_;
    bool uncertain_ = false;
  public:
    unsigned nodes;
    uint64_t epoch;
    uint64_t busy = 0, full = 0;
#ifdef P5_CHI
    static constexpr uint64_t plane_bytes = dsm::large_size;
#else
    static constexpr uint64_t plane_bytes = dsm::compat_size;
#endif
    Transport(const std::string &dir, unsigned count, uint64_t e, bool init = false)
        : nodes(count), epoch(e) {
        if (!count || count > max_nodes || !e) throw std::runtime_error("topology/epoch");
        for (unsigned n = 0; n < count; ++n) {
#ifdef P5_CHI
            void *base = reinterpret_cast<void *>(dsm::platform::se_segment(n, 0, count, 1, plane_bytes).base);
            (void)dir;
#elif defined(P5_SE)
            // Atomic SE functional backend: config maps this VA to a reserved shared PA.
            // P2 pointer/ring/ARM LL-SC are unchanged; this is not CHI/UBCC timing.
            void *base = reinterpret_cast<void *>(0x2000000000ULL + n * dsm::compat_size);
            (void)dir;
#else
            int fd = open((dir + "/plane" + std::to_string(n)).c_str(),
                          O_RDWR | (init ? O_CREAT | O_EXCL : 0), 0600);
            if (fd < 0) throw std::runtime_error("open DSM plane");
            if (init && ftruncate(fd, dsm::compat_size)) throw std::runtime_error("size plane");
            struct stat st{};
            if (fstat(fd, &st) || uint64_t(st.st_size) != dsm::compat_size)
                throw std::runtime_error("DSM plane length");
            void *base = mmap(nullptr, dsm::compat_size, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
            close(fd);
            if (base == MAP_FAILED) throw std::runtime_error("map DSM plane");
#endif
            maps_.push_back(base);
            segments_.push_back({n, 0, plane_bytes, reinterpret_cast<uintptr_t>(base)});
            auto &p = plane(n);
            if (init) {
#ifdef P5_CHI
                // Each independent node initializes only its own plane. The
                // caller supplies P5_NODE in its guest environment.
                const char *owner = std::getenv("P5_NODE");
                if (!owner) throw std::runtime_error("P5_NODE missing");
                if (n == std::stoul(owner)) {
#endif
                dsm::platform::initialize(&p);
                p.epoch = e; p.nodes = count;
                dsm::platform::store(&p.ready, magic);
#ifdef P5_CHI
                }
#endif
            }
#ifndef P5_CHI
            if (dsm::platform::load(&p.ready) != magic || p.epoch != e || p.nodes != count)
                throw std::runtime_error("DSM ABI/epoch/topology mismatch");
#endif
        }
#ifdef P5_CHI
        // Do not wait for remote initialization before initializing the local
        // plane: all nodes must publish locally before any cross-node wait.
        for (unsigned n = 0; n < count; ++n) {
            auto end = deadline();
            while (dsm::platform::load(&plane(n).ready) != magic) {
                if (std::chrono::steady_clock::now() > end) throw std::runtime_error("CHI plane ready timeout");
                backoff();
            }
            if (plane(n).epoch != e || plane(n).nodes != count)
                throw std::runtime_error("CHI epoch/topology mismatch");
        }
#endif
    }
    ~Transport() {
#ifndef P5_SE
        for (auto p : maps_) munmap(p, dsm::compat_size);
#endif
    }
    Plane &plane(unsigned n) { return *static_cast<Plane *>(maps_.at(n)); }
    dsm::ptr pointer(unsigned home, const Mailbox *box) {
        return dsm::ptr::make(home, 0, reinterpret_cast<uintptr_t>(box) - segments_.at(home).base);
    }
    Mailbox &resolve(uint64_t bits) {
        return dsm::space(segments_).at<Mailbox>(dsm::ptr{bits});
    }
    uint64_t sequence(Ring &ring, unsigned producer) {
        // Attach/restart only at a quiescent boundary; one live owner per producer.
        dsm::guard g(ring.gate);
        return ring.last[producer] + 1;
    }
    void send(Ring &ring, dsm::message message) {
        auto end = deadline();
        for (;;) {
            auto a = ring.try_push(message);
            if (a == dsm::admission::accepted) return;
            if (a == dsm::admission::busy) ++busy;
            else if (a == dsm::admission::full) ++full;
            else throw std::runtime_error("DSM sequence/admission violation");
            if (std::chrono::steady_clock::now() > end) throw std::runtime_error("DSM send timeout");
            backoff();
        }
    }
    Response rpc(unsigned node, unsigned lane, unsigned target, Request request) {
        if (uncertain_) throw std::runtime_error("transport outcome unknown: quiesce/restart before mailbox reuse");
        uncertain_ = true;
        auto &local = plane(node);
        auto &box = local.boxes[lane][target];
        auto &rq = plane(target).requests[lane];
        unsigned producer = node * workers + lane;
        uint64_t seq = sequence(rq, producer);
        request.request_id = seq;
        publish(&box.request, request);
        auto ptr = pointer(node, &box);
        send(rq, {producer, seq, ptr.bits});
        dsm::message m{};
        auto end = deadline();
        while (!local.responses[lane].try_pop(m)) {
            if (std::chrono::steady_clock::now() > end) throw std::runtime_error("DSM response timeout (outcome unknown)");
            backoff();
        }
        if (m.value != ptr.bits || m.producer != target * workers + lane)
            throw std::runtime_error("DSM response routing mismatch");
        auto response = copy(&box.response);
        if (response.request_id != seq || response.tx != request.tx)
            throw std::runtime_error("DSM response identity mismatch");
        uncertain_ = false;
        return response;
    }
};
} // namespace p5
