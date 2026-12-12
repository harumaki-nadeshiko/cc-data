#pragma once
#include "transport.hh"
namespace p5 {
struct alignas(64) Stage {
    uint64_t phase = 0;
    uint64_t start_ns = 0;
};
inline Stage &stage(unsigned home, unsigned nodes) {
    auto s = dsm::platform::se_segment(home, 0, nodes, 1, dsm::large_size);
    return *reinterpret_cast<Stage *>(s.base + 65536);
}
inline void rendezvous(unsigned node, unsigned nodes, uint64_t phase) {
    dsm::platform::store(&stage(node, nodes).phase, phase);
    auto end = deadline();
    for (unsigned n = 0; n < nodes; ++n) {
        while (dsm::platform::load(&stage(n, nodes).phase) < phase) {
            if (std::chrono::steady_clock::now() > end) throw std::runtime_error("CHI stage timeout");
            backoff();
        }
    }
}
inline uint64_t functional_start(unsigned node, unsigned nodes, uint64_t ready_phase) {
    rendezvous(node, nodes, ready_phase);
    if (node == 0) {
        uint64_t ns = std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now().time_since_epoch()).count();
        dsm::platform::store(&stage(0, nodes).start_ns, ns + 10000000); // 10ms simulated lead
    }
    rendezvous(node, nodes, ready_phase + 1);
    auto ns = dsm::platform::load(&stage(0, nodes).start_ns);
    std::this_thread::sleep_until(std::chrono::steady_clock::time_point(std::chrono::nanoseconds(ns)));
    return ns;
}
}
