#ifndef CC_TEST_ONLY_ORDER_DELIVERY_HH
#define CC_TEST_ONLY_ORDER_DELIVERY_HH

// TEST-ONLY primitive: correctness tests only; MUST NOT be used by production
// application workloads. No protocol/ABI layout changes. The host opt-in and
// explicit ocontrol(8) are both required before this page can affect delivery.
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <string>
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>

namespace cc { namespace testonly {
inline bool enabled() {
    const char *v = std::getenv("EP_SE_PRIMITIVES");
    return v && std::strcmp(v, "1") == 0;
}
// The handshake, not a long blind delay, guarantees the observation window.
// Keep a small measured lower bound to avoid millions of pointless q polls.
constexpr uint64_t DeliveryDelay = 200001;
struct alignas(64) Delivery {
    uint64_t epoch = 0, observer = 0, observerStart = 0;
    uint64_t open = 0, generation = 0, cut = 0, fence = 0;
    uint64_t targetGeneration = 0, targetSeq = 0, targetReq = 0, targetLine = 0;
    uint64_t arrived = 0, released = 0, delay = 0, consumed = 0;
};
inline uint64_t load(const uint64_t &v) { return __atomic_load_n(&v, __ATOMIC_ACQUIRE); }
inline void store(uint64_t &v, uint64_t x) { __atomic_store_n(&v, x, __ATOMIC_RELEASE); }
inline Delivery *mapDelivery(const char *ipc, uint64_t session, unsigned nodes) {
    if (!enabled() || !ipc || !nodes) return nullptr;
    const auto path = std::string(ipc) + "/test-only-order-delivery-" + std::to_string(session);
    const int fd = ::open(path.c_str(), O_RDWR | O_CREAT, 0600);
    const size_t bytes = nodes * 4 * sizeof(Delivery);
    if (fd < 0) return nullptr;
    if (::ftruncate(fd, bytes)) { ::close(fd); return nullptr; }
    void *p = ::mmap(nullptr, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    ::close(fd);
    return p == MAP_FAILED ? nullptr : static_cast<Delivery *>(p);
}
inline bool covered(const Delivery &d, uint64_t epoch, uint64_t generation, uint64_t seq) {
    return load(d.epoch) == epoch && load(d.open) &&
        load(d.generation) == generation && seq && seq <= load(d.cut);
}
// Called with the delivering process's own clock: clocks from different
// processes are never subtracted. Observer progress is a real completion count.
inline bool ready(const Delivery &d, uint64_t epoch, uint64_t generation,
                  uint64_t seq, uint64_t now, uint64_t &start, uint64_t observer) {
    if (!covered(d, epoch, generation, seq)) return false;
    if (!start) start = now;
    return now - start >= DeliveryDelay && observer > load(d.observerStart);
}
inline uint64_t targetOffset(uint64_t argument) {
    return argument == 3 || argument == 4 ? 0x206000 : 0x200000;
}
} }
#endif
