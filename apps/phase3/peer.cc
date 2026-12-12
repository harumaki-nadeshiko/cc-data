// Standalone IPC conformance peer, independent of the Phase-1/2 harnesses.
#include "framework/iface/Message.hh"
#include "framework/iface/Port.hh"
#include "protocol/CoherenceMessage.hh"
#include <cstring>
#include <iostream>
#include <set>
#include <thread>
#include <vector>
using namespace framework;
int main(int argc, char **argv) {
    if (!std::getenv("PHASE3_DOCKER") || argc != 3) return 2;
    try {
        unsigned node = std::stoul(argv[1]), nodes = std::stoul(argv[2]);
        PortConfig cfg{"ubio", "networksim", "network", node, 0, nodes, 1};
        auto *port = CreatePort(cfg);
        if (!port) throw std::runtime_error("peer port");
        constexpr unsigned messages = 384, bytes = 1024;
        auto transmit = [&](unsigned seq, uint64_t timestamp) {
            std::vector<unsigned char> payload(bytes, static_cast<unsigned char>(seq));
            auto *m = AllocateSendMessage(port, timestamp);
            SetMessageSourceId(m, node); SetMessageTargetId(m, (node + 1) % nodes);
            SetMessageRequestId(m, seq + 1); SetMessagePayload(m, payload.data(), payload.size());
            if (!SendMessage(port, m)) throw std::runtime_error("peer send");
        };
        // Explicit endpoint credit window: keep room for control heartbeats
        // behind data in the shared FIFO transport (no unbounded pre-injection).
        constexpr unsigned window = 32;
        unsigned sent = 0;
        while (sent < window) transmit(sent++, 0);
        uint64_t tick = 0, last = 0;
        std::set<unsigned> received;
        bool exiting = false, acknowledged = false;
        while (!acknowledged) {
            EmitSync(port, tick);
            ReceiveStatus status;
            const auto *m = ReceiveMessage(port, tick, &status);
            if (status == ReceiveStatus::Message && m && GetMessageType(m) == MessageType::Payload) {
                if (GetMessagePayloadSize(m) == sizeof(cc::glob::CoherenceMessage)) {
                    auto *coh = static_cast<const cc::glob::CoherenceMessage*>(GetMessagePayloadData(m));
                    if (!exiting || coh->h.type != cc::glob::CoherenceMessageType::NetworkExit ||
                        coh->h.flags != cc::glob::CFLAG_NETWORK_EXIT_ACK || coh->h.reqId != 10000 + node)
                        throw std::runtime_error("exit ack identity");
                    acknowledged = true;
                } else {
                    auto seq = GetMessageRequestId(m) - 1;
                    auto *data = static_cast<const unsigned char*>(GetMessagePayloadData(m));
                    if (seq >= messages || GetMessagePayloadSize(m) != bytes ||
                        GetMessageSourceId(m) != (node + nodes - 1) % nodes ||
                        GetMessageTargetId(m) != node || GetMessageTimestamp(m) < 133000 ||
                        GetMessageTimestamp(m) < last || !received.insert(seq).second)
                        throw std::runtime_error("packet identity/order/time");
                    for (unsigned i = 0; i < bytes; ++i)
                        if (data[i] != static_cast<unsigned char>(seq)) throw std::runtime_error("payload corruption");
                    last = GetMessageTimestamp(m);
                    if (seq == 0) std::cout << "[PHASE3-FIRST] tick=" << last << '\n';
                    if (sent < messages) transmit(sent++, tick);
                }
            }
            if (received.size() == messages && !exiting) {
                cc::glob::CoherenceMessage exit;
                exit.h.type = cc::glob::CoherenceMessageType::NetworkExit;
                exit.h.srcNode = exit.h.dstNode = node;
                exit.h.reqId = 10000 + node; exit.h.seqNum = 1;
                auto *out = AllocateSendMessage(port, tick);
                SetMessageSourceId(out, node); SetMessageTargetId(out, node);
                SetMessageRequestId(out, exit.h.reqId); SetMessagePayload(out, &exit, sizeof(exit));
                if (!SendMessage(port, out)) throw std::runtime_error("exit send");
                exiting = true;
            }
            auto safe = SafeTimestamp(port, tick);
            if (safe > tick) tick = safe;
            else std::this_thread::yield();
        }
        std::cout << "{\"node\":" << node << ",\"received\":" << received.size()
                  << ",\"last_delivery_tick\":" << last << ",\"exit_ack\":true}\n";
        DestroyPort(port);
    } catch (const std::exception &e) { std::cerr << e.what() << '\n'; return 1; }
}
