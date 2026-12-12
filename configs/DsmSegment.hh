#pragma once
#include <cstdint>
#include <cstdlib>
#include <stdexcept>
#include <string>
#include <new>
#include <sys/mman.h>

namespace cc { namespace config {
// Launch every simulator/UBIO process with the same value. Absent means legacy.
inline uint64_t dsmSegmentBytes() {
    const char *v = std::getenv("DSM_SEGMENT_BYTES");
    if (!v) return 128ULL << 20;
    if (std::string(v) == "134217728") return 128ULL << 20;
    if (std::string(v) == "2147483648") return 2ULL << 30;
    throw std::invalid_argument("DSM_SEGMENT_BYTES must be 134217728 or 2147483648");
}
// Direct-indexed, zero-filled home memory, allocated lazily by the OS.
class DsmBacking {
    uint8_t *base_;
    uint64_t bytes_;
  public:
    explicit DsmBacking(uint64_t bytes) : bytes_(bytes) {
        void *p = mmap(nullptr, bytes, PROT_READ | PROT_WRITE,
                       MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE, -1, 0);
        if (p == MAP_FAILED) throw std::bad_alloc();
        base_ = static_cast<uint8_t *>(p);
    }
    ~DsmBacking() { munmap(base_, bytes_); }
    DsmBacking(const DsmBacking &) = delete;
    DsmBacking &operator=(const DsmBacking &) = delete;
    uint8_t *data() { return base_; }
    const uint8_t *data() const { return base_; }
};
} }
