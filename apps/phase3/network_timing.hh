#ifndef APPS_PHASE3_NETWORK_TIMING_HH
#define APPS_PHASE3_NETWORK_TIMING_HH
#include <algorithm>
#include <cstdint>
#include <deque>
#include <map>
#include <stdexcept>
#include <vector>

namespace phase3 {
constexpr uint64_t Hz = 1000000000000ULL;
inline uint64_t serialTicks(uint64_t bytes, uint64_t rate) {
    if (!rate || bytes > UINT64_MAX / Hz) throw std::invalid_argument("network rate/size");
    const auto product = bytes * Hz;
    return product / rate + (product % rate != 0);
}
struct NetworkParams {
    uint64_t portRate = 32000000000ULL;
    uint64_t fabricRate = 256000000000ULL;
    uint64_t propagation = 100000;
    uint64_t queueBytes = 262144;
    uint64_t headerBytes = 40;
};
struct Reservation {
    bool accepted = false;
    uint64_t ready = 0, retry = 0, bytes = 0, wait = 0;
};
struct PortState {
    uint64_t busy = 0, bytes = 0, peak = 0, occupancy = 0, wait = 0;
    std::deque<std::pair<uint64_t, uint64_t>> release;
    void retire(uint64_t now) {
        while (!release.empty() && release.front().first <= now) {
            occupancy -= release.front().second;
            release.pop_front();
        }
    }
    void reserve(uint64_t end, uint64_t size, uint64_t delay) {
        busy = end;
        bytes += size;
        occupancy += size;
        peak = std::max(peak, occupancy);
        wait += delay;
        release.emplace_back(end, size);
    }
};
// Cut-through crossbar: source, destination and fabric are occupied together.
// Serialization = max(port, fabric share), plus propagation once (not 3 hops).
// Global admission FIFO is conservative/HOL; traffic on independent ports can
// overlap subject to the aggregate fabric byte budget.
class NetworkTiming {
    NetworkParams p;
    std::vector<PortState> tx, rx;
    uint64_t fabricNext = 0, lastNow = 0;
public:
    uint64_t accepted = 0, rejected = 0, wireBytes = 0;
    std::map<unsigned, uint64_t> classBytes;
    explicit NetworkTiming(size_t ports, NetworkParams params = {})
        : p(params), tx(ports), rx(ports) {
        if (!ports || !p.portRate || !p.fabricRate || !p.queueBytes || !p.propagation)
            throw std::invalid_argument("invalid network parameters");
    }
    Reservation submit(uint64_t now, unsigned src, unsigned dst,
                       uint64_t payload, unsigned cls = 0) {
        if (src >= tx.size() || dst >= rx.size() || now < lastNow ||
            payload > UINT64_MAX - p.headerBytes)
            throw std::invalid_argument("invalid network request/time");
        lastNow = now;
        const auto bytes = payload + p.headerBytes;
        if (!bytes || bytes > p.queueBytes) throw std::invalid_argument("packet exceeds queue");
        auto &s = tx[src]; auto &d = rx[dst];
        s.retire(now); d.retire(now);
        if (s.occupancy + bytes > p.queueBytes || d.occupancy + bytes > p.queueBytes) {
            ++rejected;
            uint64_t retry = now;
            if (s.occupancy + bytes > p.queueBytes) retry = std::max(retry, s.release.front().first);
            if (d.occupancy + bytes > p.queueBytes) retry = std::max(retry, d.release.front().first);
            return {false, 0, retry, bytes, 0};
        }
        const auto start = std::max({now, s.busy, d.busy, fabricNext});
        const auto duration = std::max(serialTicks(bytes, p.portRate), serialTicks(bytes, p.fabricRate));
        const auto end = start + duration;
        // Fractional fabric slots, not full packet serialization per port.
        fabricNext = start + serialTicks(bytes, p.fabricRate);
        s.reserve(end, bytes, start - now);
        d.reserve(end, bytes, start - now);
        ++accepted; wireBytes += bytes; classBytes[cls] += bytes;
        return {true, end + p.propagation, 0, bytes, start - now};
    }
    const std::vector<PortState>& sources() const { return tx; }
    const std::vector<PortState>& destinations() const { return rx; }
};
}
#endif
