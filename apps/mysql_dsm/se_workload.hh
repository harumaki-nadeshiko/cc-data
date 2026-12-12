// Included after the existing P5 implementation: no alternate SQL/XA algorithm.
static void se_dump(Sql &sql, const std::string &dir, const std::string &name,
                    const std::string &query) {
    std::ofstream file(dir + "/" + name + ".tsv");
    if (!file) throw std::runtime_error("open SQL evidence " + name);
    auto rows = sql.query(query);
    for (auto &row : rows) {
        for (size_t i = 0; i < row.size(); ++i) file << (i ? "\t" : "") << row[i];
        file << '\n';
    }
    std::cout << "P5-SE SQL " << name << " rows=" << rows.size() << " ns=" << now_ns() << std::endl;
}
static void se_workload(const std::string &dir, unsigned nodes, uint64_t epoch, bool recovery) {
    std::set_terminate([] {
        std::cerr << "P5-SE terminate tid=" << syscall(178) << std::endl;
        // Fail the guest explicitly: P3's tgkill compatibility does not implement abort core dumps.
        _exit(70);
    });
    if (nodes < 1 || nodes > 2) throw std::runtime_error("SE gate supports one/two nodes");
    std::cout << "P5-SE START stage=" << recovery << " ns=" << now_ns() << std::endl;
    // Wait for a successful SQL connection, not merely a socket pathname.
    std::vector<std::unique_ptr<Sql>> controls;
    auto until = deadline();
    for (unsigned n = 0; n < nodes; ++n) while (controls.size() <= n) {
        try { controls.push_back(std::make_unique<Sql>(socket_path(dir, n))); }
        catch (const std::exception &error) {
            static unsigned retries = 0;
            if (!(retries++ % 100)) std::cerr << "P5-SE connect retry: " << error.what() << std::endl;
            if (std::chrono::steady_clock::now() > until) throw;
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
        }
    }
    std::cout << "P5-SE CONNECTED ns=" << now_ns() << std::endl;
    for (unsigned n = 0; n < nodes; ++n) {
    auto &sql = *controls[n];
    auto evidence = dir + "/n" + std::to_string(n);
    se_dump(sql, evidence, recovery ? "settings-recover" : "settings-prepare",
            "SELECT @@version,@@innodb_use_native_aio,@@innodb_flush_log_at_trx_commit,@@datadir");
    if (!recovery) {
        std::ifstream schema(dir + "/schema.sql");
        if (!schema) throw std::runtime_error("open schema");
        std::string text((std::istreambuf_iterator<char>(schema)), {}), query;
        std::istringstream in(text);
        while (std::getline(in, query, ';'))
            if (query.find_first_not_of(" \n\t") != std::string::npos) sql.query(query);
        sql.query("TRUNCATE p5.receipts"); sql.query("TRUNCATE p5.aborts"); sql.query("TRUNCATE p5.accounts");
        for (unsigned id = 0; id < nodes * workers * 4; ++id)
            sql.query("INSERT INTO p5.accounts VALUES(" + std::to_string(id) + ",1000,0)");
    } else {
        auto rows = sql.query("XA RECOVER");
        if (rows.size() != 1 || rows[0][3] != xid(epoch, 0, 0, 900000000))
            throw std::runtime_error("restart lost/mismatched in-doubt XA");
        se_dump(sql, evidence, "xa-after-restart", "XA RECOVER");
    }
    }
    Transport transport(dir, nodes, epoch, true);
    std::atomic<bool> agent_failed{false};
    std::vector<std::thread> services;
    for (unsigned n = 0; n < nodes; ++n) services.emplace_back([&, n] {
        try { agent(dir, nodes, epoch, n); }
        catch (const std::exception &e) { std::cerr << "SE agent " << e.what() << std::endl; agent_failed = true; }
    });
    auto stop = [&] {
        std::ofstream(dir + "/stop") << "stop\n";
        for (auto &service : services) if (service.joinable()) service.join();
    };
    try {
        for (unsigned n = 0; n < nodes; ++n)
        while (!std::filesystem::exists(dir + "/ready" + std::to_string(n) + "-0") ||
               !std::filesystem::exists(dir + "/ready" + std::to_string(n) + "-1")) {
            if (agent_failed) throw std::runtime_error("agent startup failed");
            backoff();
        }
        if (!recovery) {
            std::vector<std::thread> drivers;
            std::atomic<bool> driver_failed{false};
            for (unsigned n = 0; n < nodes; ++n) drivers.emplace_back([&, n] {
                try { driver(dir, nodes, epoch, n, 5, 2000); }
                catch (const std::exception &e) { std::cerr << e.what() << std::endl; driver_failed = true; }
            });
            for (auto &d : drivers) d.join();
            if (driver_failed) throw std::runtime_error("SE driver failed");
            Coordinator c(dir, nodes, epoch, 0, 0);
            c.transaction(900000000, true, now_ns(), "prepared");
            for (unsigned n = 0; n < nodes; ++n) {
                se_dump(*controls[n], dir + "/n" + std::to_string(n), "xa-before-restart", "XA RECOVER");
                if (!prepared(*controls[n], xid(epoch, 0, 0, 900000000))) throw std::runtime_error("expected prepared XA missing");
            }
        } else {
            for (unsigned n = 0; n < nodes; ++n) for (unsigned lane = 0; lane < workers; ++lane) {
                Coordinator c(dir, nodes, epoch, n, lane); c.recover(); c.recover();
            }
            for (unsigned i = 1; i <= 3; ++i) {
                {
                    Coordinator c(dir, nodes, epoch, 0, 0);
                    c.transaction(900000000 + i, i == 3, now_ns(), i == 2 ? "partial" : "decision");
                }
                for (unsigned n = 0; n < nodes; ++n)
                    se_dump(*controls[n], dir + "/n" + std::to_string(n), "xa-cut" + std::to_string(i), "XA RECOVER");
                { Coordinator c(dir, nodes, epoch, 0, 0); c.recover(); c.recover(); }
            }
            for (auto tx : {900000000ULL, 900000003ULL}) {
                Coordinator c(dir, nodes, epoch, 0, 0);
                for (unsigned n = 0; n < nodes; ++n)
                    if (c.call(n, tx, Op::prepare).status != 3) throw std::runtime_error("aborted XID resurrected");
            }
            for (unsigned n = 0; n < nodes; ++n) {
            auto &sql = *controls[n];
            auto evidence = dir + "/n" + std::to_string(n);
            se_dump(sql, evidence, "accounts", "SELECT id,balance,version FROM p5.accounts ORDER BY id");
            se_dump(sql, evidence, "receipts", "SELECT xid,data_sql FROM p5.receipts");
            se_dump(sql, evidence, "aborts", "SELECT xid FROM p5.aborts");
            se_dump(sql, evidence, "xa-final", "XA RECOVER");
            if (!sql.query("XA RECOVER").empty()) throw std::runtime_error("XA not closed");
            }
        }
        stop();
        if (agent_failed) throw std::runtime_error("agent failed");
        for (unsigned n = 0; n < nodes; ++n) for (unsigned lane = 0; lane < workers; ++lane) {
            auto &p = transport.plane(n);
            for (auto *ring : {&p.requests[lane], &p.responses[lane]}) {
                if (ring->head != ring->tail) throw std::runtime_error("nonempty queue");
                std::cout << "P5-SE QUEUE node=" << n << " lane=" << lane << " head=" << ring->head << " tail=" << ring->tail << std::endl;
            }
        }
        for (auto &sql : controls) sql->query("SHUTDOWN");
        std::cout << "P5-SE COMPLETE stage=" << recovery << " ns=" << now_ns() << std::endl;
    } catch (...) {
        stop();
        throw;
    }
}
