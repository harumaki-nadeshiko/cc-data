#pragma once
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <ctime>

namespace tigon_dsm {
// Standard gem5 work-item observations: no stats reset, fence or drain.
enum class marker_kind : uint64_t {
    init_end = 1, load_end = 2, run_begin = 3, run_end = 4,
    exit = 5, transaction = 6
};
inline bool markers_enabled() {
    static const bool value = getenv("TIGON_PHASE_MARKERS") != nullptr;
    return value;
}
inline uint64_t marker_ns() {
    timespec ts{};
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return uint64_t(ts.tv_sec) * 1000000000ULL + ts.tv_nsec;
}
inline void marker_trap(marker_kind kind, uint64_t commits) {
#ifdef __aarch64__
    if (getenv("TIGON_DSM_SIM")) {
        register uint64_t workid asm("x0") = 0x600000 + commits * 16 + uint64_t(kind);
        register uint64_t threadid asm("x1") = 0;
        asm volatile(".inst 0xff5a0110" : "+r"(workid), "+r"(threadid) : : "memory");
    }
#endif
}
inline void phase_marker(uint64_t node, marker_kind kind, uint64_t commits = 0) {
    if (!markers_enabled()) return;
    const char *phase = kind == marker_kind::init_end ? "init_end" :
        kind == marker_kind::load_end ? "load_end" :
        kind == marker_kind::run_begin ? "run_begin" :
        kind == marker_kind::run_end ? "run_end" : "exit";
    fprintf(stdout, "P6 PHASE node=%lu phase=%s ns=%lu commits=%lu\n",
            node, phase, marker_ns(), commits);
    fflush(stdout);
    marker_trap(kind, commits);
}
inline void transaction_marker(uint64_t node, uint64_t worker, uint64_t commits) {
    if (!markers_enabled()) {
        fprintf(stdout, "P6 TXN node=%lu worker=%lu committed=%lu\n", node, worker, commits);
        return;
    }
    fprintf(stdout, "P6 TXN node=%lu worker=%lu committed=%lu ns=%lu\n",
            node, worker, commits, marker_ns());
    fflush(stdout);
    marker_trap(marker_kind::transaction, commits);
}
} // namespace tigon_dsm
