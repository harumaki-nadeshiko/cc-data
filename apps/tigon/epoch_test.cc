// A framed test payload through the ACTUAL upstream epoch group logger.
// This verifies logger durability/replay boundaries, NOT database recovery:
// upstream TwoPLPasha redo itself is unframed and is not decoded here.
#include "platform.h"
#include "common/WALLogger.h"
#include <fstream>
#include <map>
#include <sys/stat.h>
#include <sys/wait.h>
namespace star { bool warmed_up = false; }

struct Record {
    uint64_t magic = 0x503645504f434831ULL;
    uint64_t epoch, key, value, checksum;
    Record(uint64_t e, uint64_t k, uint64_t v)
        : epoch(e), key(k), value(v), checksum(magic ^ e ^ k ^ v) {}
};
static_assert(sizeof(Record) == 40, "test wire frame");
int main(int argc, char **argv) {
    CHECK(argc == 2);
    google::InitGoogleLogging(argv[0]);
    std::string path = argv[1];
    pid_t child = fork();
    CHECK(child >= 0);
    if (child == 0) {
        tigon_dsm::atomic64 epoch{0};
        std::atomic<bool> stop{false};
        star::LockfreeLogBufferQueue queue;
        std::vector<star::LockfreeLogBufferQueue *> queues{&queue};
        star::PashaGroupCommitLogger master(path, &queues, &epoch, stop, 1);
        star::PashaGroupCommitLoggerSlave slave(&queue, &epoch);
        auto append = [&](uint64_t e, uint64_t k, uint64_t v) {
            Record r(e, k, v);
            slave.write(reinterpret_cast<char *>(&r), sizeof(r), true,
                        std::chrono::steady_clock::now());
        };
        append(0, 7, 11);
        CHECK(queue.empty());
        epoch.store(1);
        append(1, 7, 22); // Epoch change queues epoch 0; epoch 1 still private.
        CHECK(!queue.empty());
        master.do_sync();
        struct stat st;
        CHECK(stat(path.c_str(), &st) == 0 && st.st_size == sizeof(Record));
        epoch.store(2);
        append(2, 7, 99); // Queue epoch 1, leave epoch 2 volatile.
        master.do_sync();
        CHECK(stat(path.c_str(), &st) == 0 && st.st_size == 2 * sizeof(Record));
        _exit(0); // Simulated process crash: no slave.close(), no destructors.
    }
    int status;
    CHECK(waitpid(child, &status, 0) == child && WIFEXITED(status) && WEXITSTATUS(status) == 0);
    // Torn tail after the durable epochs must not be interpreted as a record.
    int fd = open(path.c_str(), O_WRONLY | O_APPEND);
    CHECK(fd >= 0);
    Record torn(2, 7, 99);
    CHECK(write(fd, &torn, 13) == 13);
    CHECK(fdatasync(fd) == 0); CHECK(close(fd) == 0);
    std::ifstream in(path, std::ios::binary);
    std::map<uint64_t, uint64_t> recovered;
    unsigned count = 0;
    Record r(0, 0, 0);
    while (in.read(reinterpret_cast<char *>(&r), sizeof(r))) {
        CHECK(r.magic == 0x503645504f434831ULL);
        CHECK(r.checksum == (r.magic ^ r.epoch ^ r.key ^ r.value));
        CHECK(r.epoch == count);
        recovered[r.key] = r.value;
        ++count;
    }
    CHECK(in.gcount() == 13 && count == 2 && recovered.at(7) == 22);
    printf("TIGON EPOCH COMPONENT PASS durable_epochs=2 replay_records=2 key=7 value=22 volatile_value_99_absent=1 torn_tail=13 database_recovery=NOT_IMPLEMENTED\n");
}
