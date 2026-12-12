#include "apps/phase3/network_timing.hh"
#include <atomic>
#include <chrono>
#include <fcntl.h>
#include <iostream>
#include <linux/futex.h>
#include <stdexcept>
#include <sys/syscall.h>
#include <thread>
#include <unistd.h>
#include <vector>
using Clock = std::chrono::steady_clock;
static long futex(std::atomic<int> &word, int op, int val) {
    return syscall(SYS_futex, &word, op | FUTEX_PRIVATE_FLAG, val, nullptr, nullptr, 0);
}
static void native() {
    constexpr int n = 20000;
    auto begin = Clock::now();
    for (int i = 0; i < n; ++i) syscall(SYS_gettid);
    auto syscallNs = std::chrono::duration<double, std::nano>(Clock::now() - begin).count() / n;
    // /dev/shm isolates syscall/copy overhead from real disk durability time.
    char path[] = "/dev/shm/phase3-XXXXXX";
    int fd = mkstemp(path);
    if (fd < 0) throw std::runtime_error("mkstemp");
    unlink(path);
    std::vector<char> data(4096, 'x');
    begin = Clock::now();
    for (int i = 0; i < n; ++i)
        if (pwrite(fd, data.data(), data.size(), 0) != 4096) throw std::runtime_error("pwrite");
    auto ioNs = std::chrono::duration<double, std::nano>(Clock::now() - begin).count() / n;
    close(fd);
    std::atomic<int> turn{0};
    auto exchange = [&](int mine) {
        for (int i = 0; i < n; ++i) {
            while (turn.load(std::memory_order_acquire) != mine) futex(turn, FUTEX_WAIT, 1 - mine);
            turn.store(1 - mine, std::memory_order_release);
            futex(turn, FUTEX_WAKE, 1);
        }
    };
    begin = Clock::now();
    std::thread peer(exchange, 1);
    exchange(0); peer.join();
    auto handoffNs = std::chrono::duration<double, std::nano>(Clock::now() - begin).count() / (2 * n);
    std::cout << "{\"syscall_ns\":" << syscallNs << ",\"io_ns\":" << ioNs
              << ",\"futex_handoff_ns\":" << handoffNs << "}\n";
}
static void network(int argc, char **argv) {
    if (argc != 8) throw std::runtime_error("microbench network port fabric propagation queue header nodes");
    phase3::NetworkParams p{std::stoull(argv[2]), std::stoull(argv[3]), std::stoull(argv[4]),
                            std::stoull(argv[5]), std::stoull(argv[6])};
    const unsigned nodes = std::stoul(argv[7]);
    phase3::NetworkTiming ping(std::max(2u, nodes), p);
    auto a = ping.submit(0, 0, 1, 64);
    auto b = ping.submit(a.ready, 1, 0, 64);
    if (!a.accepted || !b.accepted) throw std::runtime_error("ping admission");
    phase3::NetworkTiming load(std::max(2u, nodes), p);
    const unsigned flows = nodes == 1 ? 1 : nodes;
    constexpr unsigned packets = 4096;
    const uint64_t payload = 4096;
    uint64_t now = 0, last = 0;
    for (unsigned k = 0; k < packets; ++k) {
        for (unsigned i = 0; i < flows; ++i) {
            phase3::Reservation r;
            do {
                r = load.submit(now, i, nodes == 1 ? 0 : (i + 1) % nodes, payload, 7);
                if (!r.accepted) now = r.retry;
            } while (!r.accepted);
            last = std::max(last, r.ready);
        }
    }
    uint64_t peak = 0, wait = 0;
    for (const auto &s : load.sources()) { peak = std::max(peak, s.peak); wait += s.wait; }
    std::cout << "{\"nodes\":" << nodes << ",\"rtt_ticks\":" << b.ready
              << ",\"bandwidth_Bps\":" << double(load.wireBytes) * phase3::Hz / (last - p.propagation)
              << ",\"accepted\":" << load.accepted << ",\"wire_bytes\":" << load.wireBytes
              << ",\"backpressure\":" << load.rejected << ",\"peak_bytes\":" << peak
              << ",\"hol_wait_ticks\":" << wait << "}\n";
    // Full-duplex independence, finite queues, byte/class accounting, causality.
    phase3::NetworkTiming duplex(2, p);
    auto x = duplex.submit(0, 0, 1, payload, 3);
    auto y = duplex.submit(0, 1, 0, payload, 4);
    if (y.ready >= x.ready + phase3::serialTicks(payload + p.headerBytes, p.portRate) ||
        duplex.classBytes[3] != payload + p.headerBytes || !wait || !load.rejected || peak > p.queueBytes)
        throw std::runtime_error("network semantic check");
    // Independent all-to-one traffic must share the destination receive port.
    phase3::NetworkTiming fanin(3, p);
    auto first = fanin.submit(0, 0, 2, payload);
    auto second = fanin.submit(0, 1, 2, payload);
    if (second.ready - first.ready != phase3::serialTicks(payload + p.headerBytes, p.portRate))
        throw std::runtime_error("destination port contention missing");
    auto limitedParams = p;
    limitedParams.fabricRate = p.portRate / 2;
    phase3::NetworkTiming limited(2, limitedParams);
    auto capped = limited.submit(0, 0, 1, payload);
    if (capped.ready - p.propagation != phase3::serialTicks(payload + p.headerBytes, limitedParams.fabricRate))
        throw std::runtime_error("fabric limit missing");
}
int main(int argc, char **argv) {
    if (!std::getenv("PHASE3_DOCKER")) return 2;
    try {
        if (argc == 2 && std::string(argv[1]) == "native") native();
        else network(argc, argv);
    } catch (const std::exception &e) { std::cerr << e.what() << '\n'; return 1; }
}
