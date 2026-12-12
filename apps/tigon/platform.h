#pragma once
#include "apps/dsm/dsm.h"
#include <atomic>
#include <chrono>
#include <cstring>
#include <cstdlib>
#include <cstdio>
#include "phase_markers.h"

namespace tigon_dsm {
// The packed TwoPLPasha metadata reserves only 37 bits for its data pointer.
// A compact ordinal+offset, NOT dsm::ptr.bits, is used in that field.
// All shared links use this same relocatable representation; 0 means null.
void attach(unsigned node, unsigned nodes, bool simulated);
uint64_t encode(const void *p);
void *decode(uint64_t offset);
bool valid_offset(uint64_t offset);
const dsm::space &space();
unsigned node_id();

template<class T> class offset_ptr {
    uint64_t bits_ = 0;
  public:
    offset_ptr() = default;
    offset_ptr(std::nullptr_t) {}
    offset_ptr(T *p) : bits_(encode(p)) {}
    offset_ptr &operator=(T *p) { bits_ = encode(p); return *this; }
    T *get() const { return static_cast<T *>(decode(bits_)); }
    operator T *() const { return get(); }
    T *operator->() const { return get(); }
    template<class U = T> U &operator*() const { return *get(); }
};
static_assert(sizeof(offset_ptr<char>) == 8, "shared pointer ABI");

// Use Phase-2 token-aware ARM primitives for shared 64-bit metadata. Standard
// library LL/SC does not include the simulator's required pre-LL publication.
class atomic64 {
    alignas(8) uint64_t value_;
  public:
    constexpr atomic64(uint64_t v = 0) : value_(v) {}
    atomic64(const atomic64 &) = delete;
    uint64_t load(std::memory_order = std::memory_order_seq_cst) const {
        return dsm::platform::load(&value_);
    }
    void store(uint64_t v, std::memory_order = std::memory_order_seq_cst) {
        dsm::platform::store(&value_, v);
    }
    operator uint64_t() const { return load(); }
    uint64_t operator=(uint64_t v) { store(v); return v; }
    uint64_t fetch_add(uint64_t v, std::memory_order = std::memory_order_seq_cst) {
        return dsm::platform::fetch_add(&value_, v);
    }
    uint64_t fetch_sub(uint64_t v, std::memory_order o = std::memory_order_seq_cst) {
        return fetch_add(-v, o);
    }
    uint64_t exchange(uint64_t v, std::memory_order = std::memory_order_seq_cst) {
        return dsm::platform::exchange(&value_, v);
    }
    bool compare_exchange_strong(uint64_t &e, uint64_t v,
        std::memory_order = std::memory_order_seq_cst,
        std::memory_order = std::memory_order_seq_cst) {
        return dsm::platform::cas(&value_, e, v);
    }
    bool compare_exchange_weak(uint64_t &e, uint64_t v,
        std::memory_order s = std::memory_order_seq_cst,
        std::memory_order f = std::memory_order_seq_cst) {
        return compare_exchange_strong(e, v, s, f);
    }
    uint64_t operator++() { return fetch_add(1) + 1; }
    uint64_t operator++(int) { return fetch_add(1); }
    uint64_t operator--() { return fetch_sub(1) - 1; }
    uint64_t operator--(int) { return fetch_sub(1); }
    uint64_t operator+=(uint64_t v) { return fetch_add(v) + v; }
    uint64_t operator-=(uint64_t v) { return fetch_sub(v) - v; }
};
struct metadata_counters {
    uint64_t loads=0, stores=0, cas=0, failures=0, rmw=0;
};
inline thread_local metadata_counters metadata_stats;
inline void print_metadata_stats(unsigned node, const char *role) {
    const auto &s=metadata_stats;
    fprintf(stdout, "P6 METADATA node=%u role=%s loads=%lu stores=%lu cas=%lu failures=%lu rmw=%lu mode=%s\n",
        node,role,s.loads,s.stores,s.cas,s.failures,s.rmw,
#ifdef P6_METADATA_STLR_BASELINE
        "stlr-baseline"
#else
        "token-cas"
#endif
    );
    fflush(stdout);
}
// Same 8-byte layout. No private pointers, counters or lock state in shared ABI.
// A successful Phase-2 CAS is the linearization point. Its DMB-before-LDAXR
// orders protected data before STLXR, whose success means token commit, not an
// ordinary cache-line upgrade which a polling reader can repeatedly revoke.
class metadata_atomic64 : public atomic64 {
  public:
    constexpr metadata_atomic64(uint64_t v=0):atomic64(v) {}
    uint64_t load(std::memory_order o=std::memory_order_seq_cst) const {
        ++metadata_stats.loads; return atomic64::load(o);
    }
    bool compare_exchange_strong(uint64_t &e,uint64_t v,
        std::memory_order s=std::memory_order_seq_cst,
        std::memory_order f=std::memory_order_seq_cst) {
        ++metadata_stats.cas;
        bool ok=atomic64::compare_exchange_strong(e,v,s,f);
        if(ok) ++metadata_stats.rmw; else ++metadata_stats.failures;
        return ok;
    }
    void store(uint64_t v,std::memory_order o=std::memory_order_seq_cst) {
        ++metadata_stats.stores;
#ifdef P6_METADATA_STLR_BASELINE
        atomic64::store(v,o);
#else
        auto expected=load();
        while(!compare_exchange_strong(expected,v,o,std::memory_order_acquire))
            dsm::platform::relax();
#endif
    }
};
static_assert(sizeof(metadata_atomic64)==8 && alignof(metadata_atomic64)==8,
              "Tigon packed metadata word ABI");
inline void relax() { dsm::platform::relax(); }
inline uint64_t monotonic_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}
// HWDSM coherence needs publication ordering, never cache eviction masquerading
// as SWcc. SCC flush paths deliberately fail; only SCCNoOP is supported here.
inline void coherent_publish() { dsm::platform::fence(); }
[[noreturn]] inline void unsupported_swcc() {
    throw std::logic_error("HWcc/SWcc dual-region backend not implemented; use HWDSM/NoOP");
}
inline void *copy(void *dst, const void *src, size_t n) {
    auto *d = static_cast<uint8_t *>(dst);
    auto *s = static_cast<const uint8_t *>(src);
    for (size_t i = 0; i < n; ++i)
        dsm::platform::store_byte(d + i, dsm::platform::load_byte(s + i));
    return dst;
}
inline void *zero(void *dst, int value, size_t n) {
    auto *d = static_cast<uint8_t *>(dst);
    for (size_t i = 0; i < n; ++i) dsm::platform::store_byte(d + i, value);
    return dst;
}
} // namespace tigon_dsm
