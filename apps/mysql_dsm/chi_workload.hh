// Independent per-node services; cross-node transaction traffic uses Transport only.
#include "chi_sync.hh"
static void chi_workload(const std::string &dir, unsigned nodes, uint64_t epoch,
                         unsigned node, bool recovery, bool shutdown_probe=false) {
    std::cout << "P5-CHI BEGIN node=" << node << " recovery=" << recovery << " ns=" << now_ns() << std::endl;
    std::unique_ptr<Sql> control;
    auto end=deadline();
    while (!control) {
        try { control=std::make_unique<Sql>(socket_path(dir,node)); }
        catch (const std::exception &) {
            if (std::chrono::steady_clock::now()>end) throw;
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
        }
    }
    auto &sql=*control;
    auto evidence=dir+"/n"+std::to_string(node);
    std::cout << "P5-CHI SQL READY node=" << node << " ns=" << now_ns() << std::endl;
    if (shutdown_probe) {
        sql.query("SHUTDOWN");
        std::cout << "P5-SHUTDOWN query-return ns=" << now_ns() << std::endl;
        std::cout << "P5-SHUTDOWN mysql_close-enter ns=" << now_ns() << std::endl;
        control.reset(); // ~Sql invokes mysql_close synchronously.
        std::cout << "P5-SHUTDOWN mysql_close-return ns=" << now_ns() << std::endl;
        return;
    }
    se_dump(sql,evidence,recovery?"settings-recover":"settings-prepare",
            "SELECT @@version,@@innodb_use_native_aio,@@innodb_flush_log_at_trx_commit,@@datadir");
    if (!recovery) {
        std::ifstream schema(dir+"/schema.sql");
        if (!schema) throw std::runtime_error("schema missing");
        std::string text((std::istreambuf_iterator<char>(schema)),{}),query;
        std::istringstream in(text);
        while (std::getline(in,query,';')) if (query.find_first_not_of(" \t\n")!=std::string::npos) sql.query(query);
        for (auto table:{"accounts","receipts","aborts"}) sql.query(std::string("TRUNCATE p5.")+table);
        for (unsigned id=0;id<nodes*workers*4;++id)
            sql.query("INSERT INTO p5.accounts VALUES("+std::to_string(id)+",1000,0)");
    } else {
        auto rows=sql.query("XA RECOVER");
        if (node<2 && (rows.size()!=1 || rows[0][3]!=xid(epoch,0,0,900000000)))
            throw std::runtime_error("CHI in-doubt restart mismatch");
        if (node>=2 && !rows.empty()) throw std::runtime_error("unexpected prepared shard");
        se_dump(sql,evidence,"xa-after-restart","XA RECOVER");
    }
    Transport t(dir,nodes,epoch,true);
    std::atomic<bool> failed{false};
    std::thread service([&] {try {agent(dir,nodes,epoch,node);} catch (...) {failed=true;} });
    auto stop=[&] {std::ofstream(dir+"/stop")<<"stop\n";if(service.joinable())service.join();};
    try {
        while (!std::filesystem::exists(dir+"/ready"+std::to_string(node)+"-0") ||
               !std::filesystem::exists(dir+"/ready"+std::to_string(node)+"-1")) {
            if(failed)throw std::runtime_error("CHI agent startup");
            backoff();
        }
        auto start=p5::functional_start(node,nodes,10);
        std::cout << "P5-CHI WINDOW node=" << node << " start_ns=" << start << " actual_ns=" << now_ns() << std::endl;
        if (!recovery) {
            driver(dir,nodes,epoch,node,5,2000);
            p5::rendezvous(node,nodes,20);
            if(node==0) {Coordinator c(dir,nodes,epoch,node,0);c.transaction(900000000,true,now_ns(),"prepared");}
            p5::rendezvous(node,nodes,21);
            se_dump(sql,evidence,"xa-before-restart","XA RECOVER");
        } else {
            for(unsigned lane=0;lane<workers;++lane) {Coordinator c(dir,nodes,epoch,node,lane);c.recover();c.recover();}
            p5::rendezvous(node,nodes,20);
            for(unsigned i=1;i<=3;++i) {
                if(node==0) {Coordinator c(dir,nodes,epoch,0,0);c.transaction(900000000+i,i==3,now_ns(),i==2?"partial":"decision");}
                p5::rendezvous(node,nodes,21+i*3);
                se_dump(sql,evidence,"xa-cut"+std::to_string(i),"XA RECOVER");
                p5::rendezvous(node,nodes,22+i*3);
                if(node==0) {Coordinator c(dir,nodes,epoch,0,0);c.recover();c.recover();}
                p5::rendezvous(node,nodes,23+i*3);
            }
            if(node==0) for(auto tx:{900000000ULL,900000003ULL}) {
                Coordinator c(dir,nodes,epoch,0,0);
                for(unsigned n=0;n<2;++n) if(c.call(n,tx,Op::prepare).status!=3) throw std::runtime_error("CHI aborted replay");
            }
            p5::rendezvous(node,nodes,40);
            se_dump(sql,evidence,"accounts","SELECT id,balance,version FROM p5.accounts ORDER BY id");
            se_dump(sql,evidence,"receipts","SELECT xid,data_sql FROM p5.receipts");
            se_dump(sql,evidence,"aborts","SELECT xid FROM p5.aborts");
            se_dump(sql,evidence,"xa-final","XA RECOVER");
            if(!sql.query("XA RECOVER").empty())throw std::runtime_error("CHI XA not closed");
        }
        p5::rendezvous(node,nodes,50);
        stop();
        if(failed)throw std::runtime_error("CHI agent failed");
        for(unsigned lane=0;lane<workers;++lane) for(auto *ring:{&t.plane(node).requests[lane],&t.plane(node).responses[lane]}) {
            if(ring->head!=ring->tail)throw std::runtime_error("CHI queue not drained");
            std::cout<<"P5-CHI QUEUE node="<<node<<" lane="<<lane<<" head="<<ring->head<<" tail="<<ring->tail<<std::endl;
        }
        p5::rendezvous(node,nodes,51);
        sql.query("SHUTDOWN");
        std::cout<<"P5-CHI COMPLETE node="<<node<<" ns="<<now_ns()<<std::endl;
    } catch (...) {stop();throw;}
}
