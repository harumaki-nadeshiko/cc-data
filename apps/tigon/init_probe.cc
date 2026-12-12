// Extraction boundary: actual tiny TPC-C initialization plus pthread lifecycle.
// No Coordinator, transaction, CXL transport, epoch logger, or DSM allocation.
#include "benchmark/tpcc/Database.h"
#include <boost/algorithm/string.hpp>
#include "core/Macros.h"
#include "protocol/TwoPL/TwoPLHelper.h"
#include "protocol/Sundial/SundialHelper.h"
#include <thread>
#include <atomic>
#include <cstdio>
bool do_tid_check = false;
int main(int argc, char **argv) {
    google::InitGoogleLogging(argv[0]);
    google::AllowCommandLineReparsing();
    google::ParseCommandLineFlags(&argc, &argv, true);
    setvbuf(stdout, nullptr, _IONBF, 0);
    star::tpcc::Context context;
    SETUP_CONTEXT(context);
    star::tpcc::Database db;
    db.initialize(context);
    db.check_consistency(context);
    std::atomic<unsigned> arrived{0};
    std::vector<std::thread> threads;
    for (unsigned i=0; i<4; ++i) threads.emplace_back([&, i] {
        std::vector<uint64_t> data(32768, i+1);
        arrived.fetch_add(1);
        while (arrived.load() != 4) std::this_thread::yield();
        uint64_t sum=0;
        for (unsigned round=0; round<2; ++round)
            for (size_t k=0; k<data.size(); k+=8) { sum+=data[k]; data[k]++; }
        CHECK(sum == 4096*(2*(i+1)+1));
        printf("P6 INIT WORKER id=%u sum=%lu\n", i, sum);
    });
    for (auto &t:threads) t.join();
    printf("P6 INIT PROBE PASS threads=4 init_consistency=1\n");
}
