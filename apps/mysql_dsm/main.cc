#include "transport.hh"
#include "sql.hh"
#include "journal.hh"
#include <atomic>
#include <condition_variable>
#include <deque>
#include <iostream>
#include <mutex>
#include <set>

using namespace p5;
static std::string xid(uint64_t epoch, unsigned node, unsigned lane, uint64_t tx) {
    return "p5_" + std::to_string(epoch) + "_" + std::to_string(node) + "_" +
           std::to_string(lane) + "_" + std::to_string(tx);
}
static std::string socket_path(const std::string &dir, unsigned n) {
    return dir + "/n" + std::to_string(n) + "/mysql.sock";
}
static uint64_t now_ns() {
    return std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::steady_clock::now().time_since_epoch()).count();
}
static bool prepared(Sql &sql, const std::string &id) {
    for (auto &row : sql.query("XA RECOVER")) if (row.at(3) == id) return true;
    return false;
}
static bool receipt(Sql &sql, const std::string &id) {
    return !sql.query("SELECT xid FROM p5.receipts WHERE xid='" + id + "'").empty();
}
static Response execute(Sql &sql, const Request &r, unsigned node, unsigned nodes) {
    Response out{}; out.request_id = r.request_id; out.tx = r.tx;
    if (r.coordinator >= nodes || r.lane >= workers || r.pairs > 4 || !r.pairs)
        throw std::runtime_error("invalid request fields");
    const auto id = xid(r.epoch, r.coordinator, r.lane, r.tx);
    const auto quoted = "'" + id + "'";
    bool aborted = !sql.query("SELECT xid FROM p5.aborts WHERE xid=" + quoted).empty();
    if (r.op != Op::prepare) {
        if (r.op != Op::commit && r.op != Op::rollback) throw std::runtime_error("invalid op");
        if (r.op == Op::commit && aborted) throw std::runtime_error("commit contradicts abort tombstone");
        if (r.op == Op::rollback) {
            if (receipt(sql, id)) throw std::runtime_error("rollback contradicts committed receipt");
            // Durable before resolving the prepared branch, so reconnect/retry cannot resurrect it.
            sql.query("INSERT IGNORE INTO p5.aborts VALUES(" + quoted + ")");
        }
        if (prepared(sql, id)) sql.query(std::string("XA ") + (r.op == Op::commit ? "COMMIT " : "ROLLBACK ") + quoted);
        // A missing XID alone is never proof of success; check the atomic branch receipt.
        if (receipt(sql, id) != (r.op == Op::commit)) throw std::runtime_error("outcome/receipt mismatch");
        return out;
    }
    if (aborted) { out.status = 3; return out; }
    if (prepared(sql, id) || receipt(sql, id)) {
        out.status = 2; // Duplicate application request: no data SQL replay.
        return out;
    }
    bool active = false, ended = false;
    try {
        sql.query("XA START " + quoted); active = true;
        for (unsigned i = 0; i < r.pairs; ++i) {
            auto key = std::to_string(r.key + i);
            auto rows = sql.query("SELECT balance FROM p5.accounts WHERE id=" + key + " FOR UPDATE");
            if (rows.size() != 1) throw std::runtime_error("missing account");
            out.reads[i] = std::stoll(rows[0][0]);
            ++out.data_sql;
            sql.query("UPDATE p5.accounts SET balance=balance" + std::string(i % 2 ? "-" : "+") +
                      std::to_string(r.delta) + ",version=version+1 WHERE id=" + key);
            if (sql.affected() != 1) throw std::runtime_error("UPDATE affected rows");
            ++out.data_sql;
        }
        sql.query("INSERT INTO p5.receipts VALUES(" + quoted + "," + std::to_string(out.data_sql) + ")");
        sql.query("XA END " + quoted); ended = true;
        sql.query("XA PREPARE " + quoted); active = false;
    } catch (...) {
        if (active) {
            // Best effort cleanup; caller still records a durable ABORT and resolves via DSM.
            try { if (!ended) sql.query("XA END " + quoted); sql.query("XA ROLLBACK " + quoted); }
            catch (...) {}
        }
        throw;
    }
    (void)node;
    return out;
}
static void agent(const std::string &dir, unsigned nodes, uint64_t epoch, unsigned node) {
    std::atomic<bool> failed{false};
    std::vector<std::thread> threads;
    for (unsigned lane = 0; lane < workers; ++lane) {
      try { threads.emplace_back([&, lane] {
        try {
            Transport t(dir, nodes, epoch);
            Sql sql(socket_path(dir, node));
            std::ofstream log(dir + "/agent" + std::to_string(node) + "-" + std::to_string(lane) + ".tsv", std::ios::app);
            std::ofstream(dir + "/ready" + std::to_string(node) + "-" + std::to_string(lane)) << "ready\n";
            while (!std::filesystem::exists(dir + "/stop") && !failed) {
                dsm::message m{};
                if (!t.plane(node).requests[lane].try_pop(m)) { backoff(); continue; }
                auto &box = t.resolve(m.value);
                auto r = copy(&box.request);
                if (r.epoch != epoch || r.lane != lane || r.request_id != m.sequence ||
                    m.producer != r.coordinator * workers + lane)
                    throw std::runtime_error("request envelope mismatch");
                Response response{}; response.request_id = r.request_id; response.tx = r.tx;
                auto started = now_ns();
                try { response = execute(sql, r, node, nodes); }
                catch (const std::exception &e) {
                    response.status = 1;
                    std::strncpy(response.error, e.what(), sizeof(response.error) - 1);
                }
                log << r.coordinator << '\t' << r.lane << '\t' << r.tx << '\t' << r.request_id
                    << '\t' << uint64_t(r.op) << '\t' << response.status << '\t' << response.data_sql
                    << '\t' << started << '\t' << now_ns() << '\n';
                log.flush();
                publish(&box.response, response);
                auto &ring = t.plane(r.coordinator).responses[lane];
                unsigned producer = node * workers + lane;
                t.send(ring, {producer, t.sequence(ring, producer), m.value});
            }
            std::cout << "AGENT node=" << node << " lane=" << lane << " ring_busy=" << t.busy << " ring_full=" << t.full << '\n';
        } catch (const std::exception &e) { std::cerr << "agent: " << e.what() << '\n'; failed = true; }
      }); } catch (const std::exception &e) {
        std::cerr << "agent thread creation lane=" << lane << ": " << e.what() << std::endl;
        failed = true;
        for (auto &thread : threads) thread.join();
        throw;
      }
    }
    for (auto &thread : threads) {
        try { thread.join(); }
        catch (const std::exception &e) {
            std::cerr << "agent join: " << e.what() << std::endl;
            std::terminate();
        }
    }
    if (failed) throw std::runtime_error("agent worker failed");
}
class Coordinator {
    Transport t;
    unsigned node, lane;
    Journal journal;
    std::ofstream events;
  public:
    Coordinator(const std::string &dir, unsigned nodes, uint64_t epoch, unsigned n, unsigned w)
        : t(dir, nodes, epoch), node(n), lane(w),
          journal(dir + "/decision" + std::to_string(n) + "-" + std::to_string(w) + ".log"),
          events(dir + "/transactions" + std::to_string(n) + "-" + std::to_string(w) + ".tsv", std::ios::app) {}
    ~Coordinator() {
        std::cout << "COORD node=" << node << " lane=" << lane << " ring_busy=" << t.busy << " ring_full=" << t.full << '\n';
    }
    uint64_t mask() { return (1ULL << node) | (1ULL << ((node + 1) % t.nodes)); }
    Request request(uint64_t tx, Op op) {
        return {t.epoch, tx, node, lane, 0, op, t.nodes == 1 ? 4ULL : 2ULL,
                (node * workers + lane) * 4ULL, 1};
    }
    Response call(unsigned target, uint64_t tx, Op op) {
        auto r = t.rpc(node, lane, target, request(tx, op));
        if (r.status == 1) throw std::runtime_error(r.error);
        return r;
    }
    void finish(uint64_t tx, uint64_t participants, char decision, bool partial = false) {
        for (unsigned target = 0; target < t.nodes; ++target) if (participants & (1ULL << target)) {
            call(target, tx, decision == 'C' ? Op::commit : Op::rollback);
            if (partial) return;
        }
        journal.append('F', tx, participants);
    }
    void recover() {
        for (auto &[tx, r] : journal.scan()) if (!r.done) {
            if (!r.decision) { journal.append('A', tx, r.mask); r.decision = 'A'; }
            finish(tx, r.mask, r.decision);
            std::cout << "RECOVER node=" << node << " lane=" << lane << " tx=" << tx
                      << " decision=" << r.decision << '\n';
        }
    }
    void transaction(uint64_t tx, bool abort, uint64_t scheduled, const std::string &inject = "") {
        uint64_t started = now_ns(), participants = mask(), statements = 0;
        if (journal.scan().count(tx)) throw std::runtime_error("logical transaction ID already journaled");
        journal.append('B', tx, participants);
        try {
            for (unsigned target = 0; target < t.nodes; ++target) if (participants & (1ULL << target)) {
                auto r = call(target, tx, Op::prepare);
                if (r.status) throw std::runtime_error("unexpected duplicate fresh transaction");
                statements += r.data_sql;
                events << "READ\t" << tx << '\t' << target;
                for (unsigned i = 0; i < request(tx, Op::prepare).pairs; ++i) events << '\t' << r.reads[i];
                events << '\n';
                if (!inject.empty()) {
                    auto duplicate = call(target, tx, Op::prepare);
                    if (duplicate.status != 2 || duplicate.data_sql) throw std::runtime_error("duplicate prepare replayed SQL");
                }
            }
            if (statements != 8) throw std::runtime_error("transaction data SQL count != 8");
        } catch (...) {
            journal.append('A', tx, participants);
            finish(tx, participants, 'A');
            throw;
        }
        events.flush();
        if (inject == "prepared") return;
        char decision = abort ? 'A' : 'C';
        journal.append(decision, tx, participants);
        if (inject == "decision") return;
        finish(tx, participants, decision, inject == "partial");
        if (inject == "partial") return;
        events << "END\t" << tx << '\t' << decision << '\t' << statements << '\t'
               << scheduled << '\t' << started << '\t' << now_ns() << '\n';
        events.flush();
    }
};
static void driver(const std::string &dir, unsigned nodes, uint64_t epoch, unsigned node,
                   unsigned count, uint64_t interval_us) {
    struct Job { uint64_t tx, scheduled; bool abort; };
    std::deque<Job> queues[workers];
    std::mutex mutex;
    std::condition_variable cv;
    bool done = false;
    std::atomic<bool> failed{false};
    std::vector<std::thread> threads;
    std::ofstream arrivals(dir + "/arrivals" + std::to_string(node) + ".tsv");
    for (unsigned lane = 0; lane < workers; ++lane) threads.emplace_back([&, lane] {
        try {
            Coordinator c(dir, nodes, epoch, node, lane);
            c.recover();
            for (;;) {
                Job j;
                {
                    std::unique_lock<std::mutex> lock(mutex);
                    cv.wait(lock, [&] { return done || !queues[lane].empty(); });
                    if (queues[lane].empty()) break;
                    j = queues[lane].front(); queues[lane].pop_front();
                }
                c.transaction(j.tx, j.abort, j.scheduled);
            }
        } catch (const std::exception &e) { std::cerr << "coordinator: " << e.what() << '\n'; failed = true; }
    });
    uint64_t start = now_ns();
    unsigned rejected = 0;
    for (unsigned i = 1; i <= count; ++i) {
        uint64_t scheduled = start + uint64_t(i - 1) * interval_us * 1000;
        std::this_thread::sleep_until(std::chrono::steady_clock::time_point(std::chrono::nanoseconds(scheduled)));
        std::lock_guard<std::mutex> lock(mutex);
        for (unsigned lane = 0; lane < workers; ++lane) {
            uint64_t tx = (node * workers + lane) * 1000000ULL + i;
            bool accept = queues[lane].size() < 64 && !failed;
            arrivals << tx << '\t' << lane << '\t' << scheduled << '\t' << now_ns() << '\t' << accept << '\n';
            if (accept) queues[lane].push_back({tx, scheduled, i % 5 == 0});
            else ++rejected;
        }
        cv.notify_all();
    }
    { std::lock_guard<std::mutex> lock(mutex); done = true; }
    cv.notify_all();
    for (auto &thread : threads) thread.join();
    std::cout << "DRIVER node=" << node << " offered=" << count * workers << " rejected=" << rejected << '\n';
    if (failed) throw std::runtime_error("coordinator worker failed");
}
#ifdef P5_SE
#include "se_workload.hh"
#endif
#ifdef P5_CHI
#include "chi_workload.hh"
#endif
int main(int argc, char **argv) {
    try {
        if (argc < 6) throw std::runtime_error("usage: mysql_dsm MODE DIR NODES EPOCH NODE [ARGS]");
        std::string mode = argv[1], dir = argv[2];
        unsigned nodes = std::stoul(argv[3]), node = std::stoul(argv[5]);
        uint64_t epoch = std::stoull(argv[4]);
        if (node >= nodes || nodes > max_nodes || !nodes || !epoch) throw std::runtime_error("invalid topology");
#ifdef P5_CHI
        if (mode == "chi-shutdown-probe") {
            chi_workload(dir,nodes,epoch,node,false,true);
            std::cout << "P5-SHUTDOWN main-return ns=" << now_ns() << std::endl;
            return 0;
        }
        if(mode=="chi-prepare" || mode=="chi-recover") {
            chi_workload(dir,nodes,epoch,node,mode=="chi-recover");return 0;
        }
#endif
#ifdef P5_SE
        if (mode == "se-prepare" || mode == "se-recover") {
            se_workload(dir, nodes, epoch, mode == "se-recover");
            return 0;
        }
#endif
        if (mode == "init") { Transport t(dir, nodes, epoch, true); }
        else if (mode == "sql") {
            Sql sql(socket_path(dir, node));
            std::string q((std::istreambuf_iterator<char>(std::cin)), {});
            for (auto &row : sql.query(q)) {
                for (size_t i = 0; i < row.size(); ++i) std::cout << (i ? "\t" : "") << row[i];
                std::cout << '\n';
            }
        } else if (mode == "load") {
            Sql sql(socket_path(dir, node));
            std::ifstream schema("apps/mysql_dsm/schema.sql");
            if (!schema) throw std::runtime_error("open schema.sql");
            std::string text((std::istreambuf_iterator<char>(schema)), {}), query;
            std::istringstream input(text);
            while (std::getline(input, query, ';')) if (query.find_first_not_of(" \n\t") != std::string::npos) sql.query(query);
            sql.query("TRUNCATE p5.receipts"); sql.query("TRUNCATE p5.accounts");
            sql.query("TRUNCATE p5.aborts");
            for (unsigned id = 0; id < nodes * workers * 4; ++id)
                sql.query("INSERT INTO p5.accounts VALUES(" + std::to_string(id) + ",1000,0)");
        } else if (mode == "agent") agent(dir, nodes, epoch, node);
        else if (mode == "run" && argc == 8) driver(dir, nodes, epoch, node, std::stoul(argv[6]), std::stoull(argv[7]));
        else if (mode == "recover") {
            for (unsigned lane = 0; lane < workers; ++lane) { Coordinator c(dir, nodes, epoch, node, lane); c.recover(); }
        } else if (mode == "inject" && argc == 9) {
            Coordinator c(dir, nodes, epoch, node, 0);
            c.transaction(std::stoull(argv[6]), std::string(argv[8]) == "abort", now_ns(), argv[7]);
        } else if (mode == "probe-aborted" && argc == 7) {
            Coordinator c(dir, nodes, epoch, node, 0);
            for (unsigned target = 0; target < nodes; ++target) if (c.mask() & (1ULL << target)) {
                auto response = c.call(target, std::stoull(argv[6]), Op::prepare);
                if (response.status != 3 || response.data_sql) throw std::runtime_error("aborted XID resurrected");
            }
        } else if (mode == "queues") {
            Transport t(dir, nodes, epoch);
            for (unsigned n = 0; n < nodes; ++n) for (unsigned w = 0; w < workers; ++w) {
                auto &p = t.plane(n);
                for (auto *ring : {&p.requests[w], &p.responses[w]}) {
                    dsm::guard g(ring->gate);
                    if (ring->head != ring->tail) throw std::runtime_error("nonempty DSM queue");
                    std::cout << n << '\t' << w << '\t' << ring->head << '\t' << ring->tail << '\n';
                }
            }
        } else throw std::runtime_error("unknown mode/arguments");
    } catch (const std::exception &e) { std::cerr << "FAIL: " << e.what() << '\n'; return 1; }
}
