#pragma once
#include "platform.h"
#include <cstddef>
#include <limits>
#include <vector>

namespace dsm {
class space {
    std::vector<segment> segments_;
  public:
    explicit space(std::vector<segment> segments) : segments_(std::move(segments)) {
        for (size_t i = 0; i < segments_.size(); ++i) {
            const auto &s = segments_[i];
            if (s.home >= 16 || s.socket >= 32 || !s.base ||
                (s.base & 63) || (s.length != compat_size && s.length != large_size) ||
                s.base > UINTPTR_MAX - s.length)
                throw std::invalid_argument("segment descriptor");
            for (size_t j = 0; j < i; ++j)
                if (segments_[j].home == s.home && segments_[j].socket == s.socket)
                    throw std::invalid_argument("duplicate plane");
        }
    }
    const segment &plane(unsigned home, unsigned socket = 0) const {
        for (const auto &s : segments_)
            if (s.home == home && s.socket == socket) return s;
        throw std::out_of_range("unmapped DSM plane");
    }
    const std::vector<segment> &segments() const { return segments_; }
    void *resolve(ptr p, uint64_t n) const {
        const auto &s = plane(p.home(), p.socket());
        s.check(p, n);
        return reinterpret_cast<void *>(s.base + p.offset());
    }
    template<class T> T &at(ptr p) const {
        auto v = resolve(p, sizeof(T));
        if (reinterpret_cast<uintptr_t>(v) % alignof(T))
            throw std::invalid_argument("DSM alignment");
        return *static_cast<T *>(v);
    }
};

inline void dsm_memcpy(const space &s, ptr dst, ptr src, uint64_t n) {
    auto *d = static_cast<uint8_t *>(s.resolve(dst, n));
    auto *b = static_cast<uint8_t *>(s.resolve(src, n));
    if (dst.home() == src.home() && dst.socket() == src.socket() && n &&
        dst.offset() < src.offset() + n && src.offset() < dst.offset() + n)
        throw std::invalid_argument("DSM memcpy overlap");
    for (uint64_t i = 0; i < n; ++i) platform::store_byte(d + i, platform::load_byte(b + i));
    // Publication is the caller's release operation; memcpy is not a barrier.
}

struct alignas(64) mutex {
    uint64_t state = 0;
    bool try_lock() { uint64_t e = 0; return platform::cas(&state, e, 1); }
    void lock() { while (!try_lock()) platform::relax(); }
    void unlock() { platform::store(&state, 0); }
};
struct guard {
    mutex &m;
    explicit guard(mutex &m_) : m(m_) { m.lock(); }
    ~guard() { m.unlock(); }
    guard(const guard &) = delete;
    guard &operator=(const guard &) = delete;
};
struct alignas(64) mcs_node { uint64_t next = 0, waiting = 0; };
struct alignas(64) mcs_lock {
    uint64_t tail = 0;
    void lock(const space &s, ptr self) {
        auto &n = s.at<mcs_node>(self);
        platform::store(&n.next, 0);
        platform::store(&n.waiting, 1);
        ptr prev{platform::exchange(&tail, self.bits)};
        if (prev) {
            platform::store(&s.at<mcs_node>(prev).next, self.bits);
            while (platform::load(&n.waiting)) platform::relax();
        }
    }
    void unlock(const space &s, ptr self) {
        auto &n = s.at<mcs_node>(self);
        auto next = platform::load(&n.next);
        if (!next) {
            auto expected = self.bits;
            if (platform::cas(&tail, expected, 0)) return;
            do { next = platform::load(&n.next); platform::relax(); } while (!next);
        }
        platform::store(&s.at<mcs_node>(ptr{next}).waiting, 0);
    }
};
// Writer preference, not FIFO. No barrier/rendezvous on lock paths.
struct alignas(64) rwlock {
    uint64_t state = 0, writers = 0;
    static constexpr uint64_t exclusive = 1ULL << 63;
    bool try_read_lock() {
        if (platform::load(&writers)) return false;
        auto n = platform::load(&state);
        return n < exclusive - 1 && platform::cas(&state, n, n + 1);
    }
    void read_lock() { while (!try_read_lock()) platform::relax(); }
    void read_unlock() { platform::fetch_add(&state, uint64_t(-1)); }
    bool try_write_lock() { uint64_t e = 0; return platform::cas(&state, e, exclusive); }
    void write_lock() {
        platform::fetch_add(&writers, 1);
        while (!try_write_lock()) platform::relax();
        platform::fetch_add(&writers, uint64_t(-1));
    }
    void write_unlock() { platform::store(&state, 0); }
};
struct alignas(64) barrier {
    uint64_t arrived = 0, sense = 0, participants = 0;
    explicit barrier(uint64_t n) : participants(n) {
        if (!n) throw std::invalid_argument("empty barrier");
    }
    // One private sense variable per participant, initially zero.
    void wait(uint64_t &local_sense) {
        local_sense ^= 1;
        if (platform::fetch_add(&arrived, 1) == participants - 1) {
            platform::store(&arrived, 0);
            platform::store(&sense, local_sense);
        } else {
            while (platform::load(&sense) != local_sense) platform::relax();
        }
    }
};

// Shared in-band metadata: one allocator arena per plane, one lock per arena.
// Allocation is 64B aligned; headers are not exposed to applications.
class allocator {
    struct alignas(64) block { uint64_t bytes, next, used, magic; };
    struct alignas(64) arena { mutex lock; uint64_t first, end, magic; };
    static constexpr uint64_t tag = 0x44534d414c4c4f43ULL;
    const space &s_;
    uint64_t start_;
    ptr p(const segment &s, uint64_t off) const { return ptr::make(s.home, s.socket, off); }
    arena &root(const segment &s) const {
        auto &a = s_.at<arena>(p(s, start_));
        if (a.magic != tag) throw std::logic_error("uninitialized DSM allocator");
        return a;
    }
  public:
    explicit allocator(const space &s, uint64_t start = 4096) : s_(s), start_(start) {
        if (start % 64) throw std::invalid_argument("arena alignment");
    }
    // Exactly one initializer, before any other participant attaches.
    void initialize() {
        for (const auto &s : s_.segments()) {
            if (start_ > s.length || s.length - start_ < sizeof(arena) + sizeof(block) + 64)
                throw std::out_of_range("arena too small");
            auto &a = s_.at<arena>(p(s, start_));
            a.lock.state = 0; a.first = start_ + sizeof(arena); a.end = s.length; a.magic = tag;
            s_.at<block>(p(s, a.first)) = {s.length - a.first - sizeof(block), 0, 0, tag};
        }
    }
    ptr alloc(uint64_t bytes, unsigned home, unsigned socket = 0) {
        if (!bytes || bytes > UINT64_MAX - 63) throw std::invalid_argument("allocation size");
        bytes = (bytes + 63) & ~63ULL;
        const auto &s = s_.plane(home, socket);
        auto &a = root(s); guard g(a.lock);
        for (auto off = a.first; off;) {
            auto &b = s_.at<block>(p(s, off));
            if (!b.used && b.bytes >= bytes) {
                if (b.bytes - bytes >= sizeof(block) + 64) {
                    auto next = off + sizeof(block) + bytes;
                    s_.at<block>(p(s, next)) = {b.bytes - bytes - sizeof(block), b.next, 0, tag};
                    b.next = next; b.bytes = bytes;
                }
                b.used = 1;
                return p(s, off + sizeof(block));
            }
            off = b.next;
        }
        return {};
    }
    ptr alloc(uint64_t bytes) {
        for (const auto &s : s_.segments()) {
            auto v = alloc(bytes, s.home, s.socket);
            if (v) return v;
        }
        return {};
    }
    void free(ptr value) {
        const auto &s = s_.plane(value.home(), value.socket());
        s.check(value, 1);
        auto &a = root(s); guard g(a.lock);
        uint64_t previous = 0;
        for (auto off = a.first; off;) {
            auto &b = s_.at<block>(p(s, off));
            if (off + sizeof(block) == value.offset()) {
                if (!b.used || b.magic != tag) throw std::invalid_argument("double free");
                b.used = 0;
                if (b.next) {
                    auto &n = s_.at<block>(p(s, b.next));
                    if (!n.used) { b.bytes += sizeof(block) + n.bytes; b.next = n.next; }
                }
                if (previous) {
                    auto &prev = s_.at<block>(p(s, previous));
                    if (!prev.used) { prev.bytes += sizeof(block) + b.bytes; prev.next = b.next; }
                }
                return;
            }
            previous = off; off = b.next;
        }
        throw std::invalid_argument("not an allocated block");
    }
};

enum class admission { accepted, duplicate, full, busy, out_of_order, invalid };
struct message { uint64_t producer, sequence, value; };
// Bounded MPSC ring, also safe for SPMC/MPMC. Serialized reservation and
// publication; deliberately NOT lock-free. try_* never spins on admission.
// Per-producer sequences start at 1 and must be contiguous, never wrap.
// Dedup persists for the lifetime of the ring, including after dequeue.
template<size_t Capacity, size_t Producers> struct alignas(64) mpsc_ring {
    static_assert(Capacity >= 2 && !(Capacity & (Capacity - 1)), "power-of-two capacity");
    static_assert(Producers > 0, "producer count");
    mutex gate;
    uint64_t head = 0, tail = 0;
    uint64_t last[Producers]{};
    struct slot { uint64_t published = 0; message item{}; } slots[Capacity];
    admission try_push(message m) {
        if (m.producer >= Producers || !m.sequence) return admission::invalid;
        if (!gate.try_lock()) return admission::busy;
        auto &l = last[m.producer];
        admission result;
        if (m.sequence <= l) result = admission::duplicate;
        else if (m.sequence != l + 1) result = admission::out_of_order;
        else if (tail - head == Capacity) result = admission::full;
        else {
            auto &s = slots[tail & (Capacity - 1)];
            s.item = m;
            platform::store(&s.published, 1);
            ++tail; l = m.sequence; result = admission::accepted;
        }
        gate.unlock();
        return result;
    }
    bool try_pop(message &m) {
        if (!gate.try_lock()) return false;
        bool ok = head != tail;
        if (ok) {
            auto &s = slots[head & (Capacity - 1)];
            if (!platform::load(&s.published)) { gate.unlock(); return false; }
            m = s.item; platform::store(&s.published, 0); ++head;
        }
        gate.unlock();
        return ok;
    }
};
} // namespace dsm
