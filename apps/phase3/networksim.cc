// Phase-3-only transport: the existing modules/networksim binary is untouched.
#include "apps/phase3/network_timing.hh"
#include "framework/iface/Message.hh"
#include "framework/iface/Port.hh"
#include "protocol/CoherenceMessage.hh"
#include <cstdlib>
#include <iostream>
#include <memory>
#include <string>
#include <thread>
using namespace framework;
using cc::glob::CoherenceMessage;
using cc::glob::CoherenceMessageType;

static phase3::NetworkParams params(char **argv) {
    return {std::stoull(argv[3]), std::stoull(argv[4]), std::stoull(argv[5]),
            std::stoull(argv[6]), std::stoull(argv[7])};
}
int main(int argc, char **argv) {
    if (!std::getenv("PHASE3_DOCKER")) return 2;
    if (argc != 8) {
        std::cerr << "networksim nodes sockets port_Bps fabric_Bps propagation_ps queue_B header_B\n";
        return 2;
    }
    try {
        const unsigned nodes = std::stoul(argv[1]), sockets = std::stoul(argv[2]);
        if (!nodes || nodes > 8 || !sockets || sockets > 2) return 2;
        const unsigned count = nodes * sockets;
        phase3::NetworkTiming model(count, params(argv));
        std::vector<Port*> ports;
        std::vector<bool> done(count, false), exit(count, false);
        std::vector<uint64_t> exitId(count);
        struct Held { Message *msg = nullptr; uint64_t retry = 0; };
        std::vector<Held> held(count); // one staging packet per producer; bounded
        struct Pending { uint64_t ready; unsigned dst; Message *msg; };
        std::deque<Pending> pending;
        for (unsigned i = 0; i < count; ++i) {
            PortConfig cfg{"networksim", "ubio", "network", i / sockets, i % sockets, nodes, sockets};
            auto *port = CreatePort(cfg);
            if (!port) throw std::runtime_error("CreatePort failed");
            ports.push_back(port);
        }
        uint64_t tick = 0, delivered = 0, exits = 0;
        auto send = [&](unsigned dst, uint64_t ready, Message *old) {
            auto *out = AllocateSendMessage(ports.at(dst), ready);
            if (!out) throw std::runtime_error("network allocation failed");
            CopyMessage(out, old);
            ReleaseMessage(old);
            if (!SendMessage(ports[dst], out)) throw std::runtime_error("network send failed");
        };
        std::cout << "[PHASE3-NETWORK] nodes=" << nodes << " sockets=" << sockets
                  << " port_Bps=" << argv[3] << " propagation_ps=" << argv[5] << std::endl;
        while (delivered < model.accepted || exits < count || !pending.empty()) {
            for (unsigned i = 0; i < count; ++i) {
                if (done[i]) continue;
                EmitSync(ports[i], tick); // a nonblocking heartbeat is retryable
                if (!held[i].msg) {
                    ReceiveStatus status;
                    auto *m = ReceiveMessage(ports[i], tick, &status);
                    if (status != ReceiveStatus::Message || !m) continue;
                    if (GetMessageType(m) == MessageType::ControlSync) continue;
                    if (GetMessageType(m) == MessageType::Terminate)
                        throw std::runtime_error("peer terminated without drained NetworkExit");
                    if (GetMessageSourceId(m) != i || GetMessageTargetId(m) >= count)
                        throw std::runtime_error("bad endpoint");
                    if (GetMessagePayloadSize(m) == sizeof(CoherenceMessage)) {
                        auto *coh = static_cast<const CoherenceMessage*>(GetMessagePayloadData(m));
                        if (coh->h.type == CoherenceMessageType::NetworkExit) {
                            if (coh->h.seqNum != 1 || !coh->h.reqId || coh->h.flags ||
                                GetMessageTargetId(m) != i || GetMessageRequestId(m) != coh->h.reqId)
                                throw std::runtime_error("invalid NetworkExit");
                            if (!exit[i]) { exit[i] = true; ++exits; }
                            exitId[i] = coh->h.reqId;
                            continue;
                        }
                    }
                    held[i].msg = AllocateSendMessage(ports[i], tick);
                    if (!held[i].msg) throw std::runtime_error("staging allocation failed");
                    CopyMessage(held[i].msg, m);
                }
                auto &h = held[i];
                if (tick < h.retry) continue;
                const auto dst = GetMessageTargetId(h.msg);
                unsigned cls = 0;
                if (GetMessagePayloadSize(h.msg) == sizeof(CoherenceMessage))
                    cls = 1 + static_cast<unsigned>(static_cast<const CoherenceMessage*>(GetMessagePayloadData(h.msg))->h.type);
                // Charge the ACTUAL fixed IPC wire payload, including padding,
                // plus explicit transport header. No free 64B data messages.
                auto r = model.submit(tick, i, dst, GetMessagePayloadSize(h.msg), cls);
                if (!r.accepted) { h.retry = r.retry; continue; }
                Pending item{r.ready, dst, h.msg}; h = {};
                auto pos = std::upper_bound(pending.begin(), pending.end(), item.ready,
                    [](uint64_t t, const Pending &p) { return t < p.ready; });
                pending.insert(pos, item);
            }
            while (!pending.empty() && pending.front().ready <= tick) {
                auto item = pending.front(); pending.pop_front();
                send(item.dst, item.ready, item.msg); ++delivered;
            }
            bool staging = false;
            for (auto &h : held) staging |= h.msg != nullptr;
            if (exits == count && pending.empty() && !staging) break;
            uint64_t safe = UINT64_MAX;
            for (unsigned i = 0; i < count; ++i)
                safe = std::min(safe, SafeTimestamp(ports[i], tick));
            if (safe > tick && safe != UINT64_MAX) tick = safe;
            else std::this_thread::yield();
        }
        for (unsigned i = 0; i < count; ++i) {
            CoherenceMessage ack;
            ack.h.type = CoherenceMessageType::NetworkExit;
            ack.h.reqId = exitId[i]; ack.h.seqNum = 1;
            ack.h.flags = cc::glob::CFLAG_NETWORK_EXIT_ACK;
            ack.h.srcNode = ack.h.dstNode = i / sockets;
            ack.h.srcSocket = ack.h.dstSocket = i % sockets;
            auto *m = AllocateSendMessage(ports[i], tick);
            SetMessageSourceId(m, i); SetMessageTargetId(m, i); SetMessageRequestId(m, exitId[i]);
            SetMessagePayload(m, &ack, sizeof(ack));
            if (!SendMessage(ports[i], m)) throw std::runtime_error("exit ack failed");
        }
        std::cout << "{\"accepted\":" << model.accepted << ",\"delivered\":" << delivered
                  << ",\"wire_bytes\":" << model.wireBytes << ",\"backpressure\":" << model.rejected
                  << ",\"end_tick\":" << tick << ",\"ports\":[";
        for (unsigned i = 0; i < count; ++i) {
            const auto &s = model.sources()[i]; const auto &d = model.destinations()[i];
            if (i) std::cout << ',';
            std::cout << "{\"tx_bytes\":" << s.bytes << ",\"rx_bytes\":" << d.bytes
                      << ",\"tx_peak\":" << s.peak << ",\"rx_peak\":" << d.peak
                      << ",\"hol_wait_ticks\":" << s.wait << ",\"tx_utilization\":"
                      << double(phase3::serialTicks(s.bytes, params(argv).portRate)) / std::max<uint64_t>(tick, 1) << '}';
        }
        std::cout << "],\"class_bytes\":{";
        bool first = true;
        for (const auto &kv : model.classBytes) {
            if (!first) std::cout << ',';
            first = false;
            std::cout << '"' << kv.first << "\":" << kv.second;
        }
        std::cout << "}}" << std::endl;
        for (auto *port : ports) DestroyPort(port);
    } catch (const std::exception &e) { std::cerr << e.what() << '\n'; return 1; }
}
