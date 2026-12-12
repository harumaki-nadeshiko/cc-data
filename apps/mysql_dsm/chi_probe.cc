#include "chi_sync.hh"
#include <iostream>
#include <cstdlib>
int main(int argc, char **argv) {
    try {
        if (argc != 3) throw std::runtime_error("node nodes");
        unsigned node = std::stoul(argv[1]), nodes = std::stoul(argv[2]);
        std::cout << "P5-CHI PROBE BEGIN node=" << node << std::endl;
        p5::Transport t("", nodes, 51001, true);
        p5::rendezvous(node, nodes, 1);
        unsigned target = (node + 1) % nodes;
        auto &box = t.plane(node).boxes[0][target];
        p5::Request r{51001, 100 + node, node, 0, 1, p5::Op::prepare, 2, 4 * node, 1};
        p5::publish(&box.request, r);
        auto ptr = t.pointer(node, &box);
        t.send(t.plane(target).requests[0], {node * 2, 1, ptr.bits});
        dsm::message incoming{};
        auto end = p5::deadline();
        while (!t.plane(node).requests[0].try_pop(incoming)) {
            if (std::chrono::steady_clock::now() > end) throw std::runtime_error("probe receive timeout");
            p5::backoff();
        }
        auto &remote_box = t.resolve(incoming.value);
        auto got = p5::copy(&remote_box.request);
        unsigned source = (node + nodes - 1) % nodes;
        if (got.coordinator != source || got.tx != 100 + source || got.epoch != 51001)
            throw std::runtime_error("probe remote request mismatch");
        p5::Response response{};
        response.request_id = 1; response.tx = got.tx; response.data_sql = 8;
        response.reads[0] = 1000 + node;
        p5::publish(&remote_box.response, response);
        t.send(t.plane(source).responses[0], {node * 2, 1, incoming.value});
        dsm::message reply{};
        while (!t.plane(node).responses[0].try_pop(reply)) {
            if (std::chrono::steady_clock::now() > end) throw std::runtime_error("probe response timeout");
            p5::backoff();
        }
        auto result = p5::copy(&box.response);
        if (reply.value != ptr.bits || result.tx != 100 + node || result.reads[0] != 1000 + target)
            throw std::runtime_error("probe response mismatch");
        p5::rendezvous(node, nodes, 2);
        for (auto *ring : {&t.plane(node).requests[0], &t.plane(node).responses[0]})
            if (ring->head != ring->tail) throw std::runtime_error("probe queue not empty");
        std::cout << "P5-CHI PROBE PASS node=" << node << " tx=" << result.tx
                  << " remote=" << result.reads[0] << " requests=1 responses=1 queues_empty=1" << std::endl;
    } catch (const std::exception &e) { std::cerr << "FAIL " << e.what() << std::endl; return 1; }
}
