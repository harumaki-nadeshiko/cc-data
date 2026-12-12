#pragma once
// The only hardware-facing boundary. No test-harness headers or syscalls.
#include <cstdint>
#include <stdexcept>
#include <new>
#include <utility>
#include <type_traits>

namespace dsm {
using offset_t = uint64_t;
constexpr uint64_t compat_size = 128ULL << 20;
constexpr uint64_t large_size = 2ULL << 30;

// Zero is null; bits [0,39] encode offset+1, [40,47] socket,
// [48,55] home. The top byte is reserved and must remain zero.
struct ptr {
    uint64_t bits = 0;
    static ptr make(unsigned home, unsigned socket, offset_t offset) {
        if (home >= 16 || socket >= 32 || offset >= (1ULL << 40) - 1)
            throw std::out_of_range("offset pointer");
        return {(uint64_t(home) << 48) | (uint64_t(socket) << 40) | (offset + 1)};
    }
    unsigned home() const { return (bits >> 48) & 255; }
    unsigned socket() const { return (bits >> 40) & 255; }
    offset_t offset() const { return (bits & ((1ULL << 40) - 1)) - 1; }
    explicit operator bool() const { return bits != 0; }
};
static_assert(sizeof(ptr) == 8, "offset ABI");

struct segment {
    unsigned home, socket;
    uint64_t length;
    uintptr_t base; // process-local mapping; never stored in shared objects
    bool contains(ptr p, uint64_t bytes) const {
        return p && !(p.bits >> 56) && p.home() == home && p.socket() == socket &&
               p.offset() <= length && bytes <= length - p.offset();
    }
    void check(ptr p, uint64_t bytes) const {
        if (!contains(p, bytes))
            throw std::out_of_range("DSM home/socket/range");
    }
};

namespace platform {
inline uintptr_t se_base(unsigned nodes, unsigned sockets, uint64_t bytes) {
    if (!nodes || nodes > 16 || !sockets || nodes * sockets > 32 ||
        (bytes != compat_size && bytes != large_size))
        throw std::invalid_argument("DSM topology/segment size");
    return (1ULL << 48) - (uint64_t(nodes) * sockets + 1) * bytes;
}
inline segment se_segment(unsigned home, unsigned socket, unsigned nodes,
                          unsigned sockets, uint64_t bytes = compat_size) {
    auto base = se_base(nodes, sockets, bytes);
    if (home >= nodes || socket >= sockets) throw std::out_of_range("DSM plane");
    return {home, socket, bytes, base + (uint64_t(home) * sockets + socket) * bytes};
}
inline uint64_t load(const uint64_t *p) {
#ifdef __aarch64__
    uint64_t v;
    asm volatile("ldar %0, [%1]" : "=r"(v) : "r"(p) : "memory");
    return v;
#else
    return __atomic_load_n(p, __ATOMIC_ACQUIRE);
#endif
}
inline void store(uint64_t *p, uint64_t v) {
#ifdef __aarch64__
    asm volatile("stlr %0, [%1]" :: "r"(v), "r"(p) : "memory");
#else
    __atomic_store_n(p, v, __ATOMIC_RELEASE);
#endif
}
inline bool cas(uint64_t *p, uint64_t &expected, uint64_t desired) {
#ifdef __aarch64__
    uint64_t old;
    unsigned status;
    // The simulator's token LL admission may recall/publish a whole line.
    // Order earlier ordinary DSM writes before that transition, including
    // writes protected by different locks that share a cache line.
    asm volatile("dmb sy\n"
                 "1: ldaxr %0, [%2]\n"
                 "cmp %0, %3\n"
                 "b.ne 2f\n"
                 "stlxr %w1, %4, [%2]\n"
                 "cbnz %w1, 1b\n"
                 "b 3f\n"
                 "2: clrex\n"
                 "3:"
                 : "=&r"(old), "=&r"(status)
                 : "r"(p), "r"(expected), "r"(desired) : "cc", "memory");
    bool ok = old == expected;
    expected = old;
    return ok;
#else
    return __atomic_compare_exchange_n(p, &expected, desired, false,
                                       __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE);
#endif
}
inline uint64_t exchange(uint64_t *p, uint64_t v) {
    auto old = load(p);
    while (!cas(p, old, v)) {}
    return old;
}
inline uint64_t fetch_add(uint64_t *p, uint64_t v) {
    auto old = load(p);
    while (!cas(p, old, old + v)) {}
    return old;
}
inline void relax() {
#ifdef __aarch64__
    asm volatile("yield" ::: "memory");
#else
    asm volatile("" ::: "memory");
#endif
}
inline void fence() {
#ifdef __aarch64__
    asm volatile("dmb sy" ::: "memory");
#else
    __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
}
inline void completion() {
#ifdef __aarch64__
    asm volatile("dsb sy" ::: "memory");
#else
    fence();
#endif
}
inline uint8_t load_byte(const uint8_t *p) {
    return __atomic_load_n(p, __ATOMIC_RELAXED);
}
inline void store_byte(uint8_t *p, uint8_t v) {
    __atomic_store_n(p, v, __ATOMIC_RELAXED);
}
// Construct privately, then publish through actual coherent byte stores.
// In SE the libc memset DC ZVA path can allocate a zero line without an
// outer permission demand. Never use that path to initialize DSM objects.
template<class T, class... Args> inline void initialize(T *p, Args&&... args) {
    static_assert(std::is_trivially_copyable<T>::value, "DSM value representation");
    T value{std::forward<Args>(args)...};
    auto *dst = reinterpret_cast<uint8_t *>(p);
    const auto *src = reinterpret_cast<const uint8_t *>(&value);
    for (uint64_t i = 0; i < sizeof(T); ++i) store_byte(dst + i, src[i]);
}
} // namespace platform
} // namespace dsm
