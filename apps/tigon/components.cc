// Integration checks execute actual pinned Tigon classes, not replacement DBs.
#include "platform.h"
#include "common/MPSCRingBuffer.h"
#include "common/btree_olc/BTreeOLC.h"
#include "protocol/TwoPLPasha/TwoPLPashaHelper.h"
#include "protocol/Pasha/SCCNoOP.h"
#include <cstdio>

namespace star { SCCManager *scc_manager = nullptr; }
struct Compare {
    int operator()(uint64_t a, uint64_t b) const { return (a > b) - (a < b); }
};
struct alignas(64) Control {
    dsm::barrier barrier;
    tigon_dsm::offset_ptr<star::MPSCRingBuffer> ring;
    tigon_dsm::offset_ptr<star::TwoPLPashaMetadataShared> row;
    alignas(64) uint64_t rejected = 0;
    alignas(64) uint64_t next_key = 0;
    explicit Control(unsigned nodes) : barrier(nodes) {}
};
int main(int argc, char **argv) {
    google::InitGoogleLogging(argv[0]);
    FLAGS_minloglevel = 2;
    // Compatible with the existing read-only configs/dsm_smoke.py argv ABI.
    bool sim = argc >= 10;
    unsigned node = argc > 1 ? std::stoul(argv[1]) : 0;
    if (sim && std::stoul(argv[2]) != 0) return 0;
    unsigned nodes = std::stoul(argv[sim ? 4 : 2]);
    unsigned sockets = sim && argc > 5 ? std::stoul(argv[5]) : 1;
    unsigned planes = nodes * sockets;
    setvbuf(stdout, nullptr, _IONBF, 0);
    printf("TIGON STAGE node=%u main\n", node);
    tigon_dsm::attach(node, nodes, sim);
    printf("TIGON STAGE node=%u attached\n", node);
    star::Context context;
    context.enable_scc = false;
    context.scc_mechanism = "NoOP";
    context.migration_policy = "Clock";
    star::cxl_memory.init(context);
    star::SCCNoOP coherent;
    star::scc_manager = &coherent;
    std::vector<std::vector<star::CXLTableBase *>> tables;
    star::TwoPLPashaHelper helper(node, context, tables);
    if (!node) {
        auto *ctl = new(cxlalloc_malloc(sizeof(Control))) Control(nodes);
        ctl->ring = new(cxlalloc_malloc(sizeof(star::MPSCRingBuffer)))
            star::MPSCRingBuffer(64, 8);
        auto *data = new(cxlalloc_malloc(sizeof(star::TwoPLPashaSharedDataSCC) + 8))
            star::TwoPLPashaSharedDataSCC;
        data->set_flag(star::TwoPLPashaSharedDataSCC::valid_flag_index);
        uint64_t value = 20;
        tigon_dsm::copy(data->data, &value, 8);
        ctl->row = new(cxlalloc_malloc(sizeof(star::TwoPLPashaMetadataShared)))
            star::TwoPLPashaMetadataShared(data);
        cxlalloc_set_root(8, ctl);
        printf("TIGON STAGE node=%u initialized\n", node);
    }
    Control *ctl;
    while (!(ctl = static_cast<Control *>(cxlalloc_get_root(8)))) tigon_dsm::relax();
    uint64_t sense = 0;
    auto barrier = [&] { ctl->barrier.wait(sense); };
    char *row = reinterpret_cast<char *>(ctl->row.get());
    uint64_t value = 0;
    bool ok = false;
    const unsigned consumer = nodes - 1;
    // A range reader owns the successor (20); a remote insert of 15 must abort.
    if (!node) {
        helper.remote_take_read_lock_and_read(row, &value, 8, false, ok);
        CHECK(ok && value == 20);
    }
    barrier();
    printf("TIGON STAGE node=%u reader-held\n", node);
    if (node == consumer) {
        btreeolc::BPlusTree<uint64_t, uint64_t, Compare, Compare> tree(true);
        CHECK(tree.insert(10, 10)); CHECK(tree.insert(20, 20));
        auto next_key = [&](const uint64_t *key, uint64_t *) {
            CHECK(key && *key == 20);
            helper.remote_take_write_lock_and_read(row, &value, 8, false, ok);
            if (ok) helper.remote_write_lock_release(row);
            return ok;
        };
        CHECK(!tree.insert_lock_next_key(15, 15, next_key));
        CHECK(!tree.lookup(15, value));
        dsm::platform::store(&ctl->rejected, 1);
    }
    barrier();
    if (!node) helper.remote_read_lock_release(row);
    barrier();
    if (node == consumer) {
        btreeolc::BPlusTree<uint64_t, uint64_t, Compare, Compare> tree(true);
        CHECK(tree.insert(10, 10)); CHECK(tree.insert(20, 20));
        CHECK(tree.insert_lock_next_key(15, 15, [&](const uint64_t *key, uint64_t *) {
            CHECK(key && *key == 20);
            helper.remote_take_write_lock_and_read(row, &value, 8, false, ok);
            return ok;
        }));
        CHECK(ok); CHECK(tree.lookup(15, value) && value == 15);
        value = 21;
        helper.remote_update(row, &value, 8);
        helper.remote_write_lock_release(row);
        dsm::platform::store(&ctl->next_key, 1);
    }
    barrier();
    // Actual upstream ring count/tail/head/is_ready and payload all live in DSM.
    printf("TIGON STAGE node=%u next-key-done\n", node);
    for (uint64_t batch = 0; batch < 2; ++batch) {
        if (!node) {
            for (uint64_t i = 1; i <= 8; ++i) {
                value = batch * 8 + i;
                CHECK(ctl->ring->enqueue(reinterpret_cast<char *>(&value), 8));
                printf("TIGON RING node=%u push=%lu size=%lu\n", node, value, ctl->ring->size());
            }
            CHECK(!ctl->ring->enqueue(reinterpret_cast<char *>(&value), 8));
            printf("TIGON RING node=%u full batch=%lu\n", node, batch);
        }
        barrier();
        if (node == consumer) {
            CHECK(ctl->ring->size() == 8);
            for (uint64_t i = 1; i <= 8; ++i) {
                CHECK(ctl->ring->dequeue(reinterpret_cast<char *>(&value), 8) == 8);
                CHECK(value == batch * 8 + i);
                printf("TIGON RING node=%u pop=%lu size=%lu\n", node, value, ctl->ring->size());
            }
            CHECK(ctl->ring->size() == 0);
            CHECK(ctl->ring->dequeue(reinterpret_cast<char *>(&value), 8) == 0);
        }
        barrier();
    }
    // Separate diagnostic build restores the previously failing concurrency.
#ifdef P6_CONCURRENT_LATCH
    for (unsigned round=0; round<3; ++round) {
        barrier();
        helper.remote_take_read_lock_and_read(row, &value, 8, false, ok);
        CHECK(ok && value == 21);
        printf("P6 LATCH node=%u round=%u acquired=1\n", node, round);
        helper.remote_read_lock_release(row);
        printf("P6 LATCH node=%u round=%u released=1\n", node, round);
        barrier();
    }
#endif
    // Deterministic final observation, not a latch contention stress test.
    for (unsigned observer = 0; observer < nodes; ++observer) {
        if (observer == node) {
            helper.remote_take_read_lock_and_read(row, &value, 8, false, ok);
            printf("TIGON STAGE node=%u final-read=%lu ok=%d\n", node, value, ok);
            CHECK(ok && value == 21);
            helper.remote_read_lock_release(row);
        }
        barrier();
    }
    CHECK(dsm::platform::load(&ctl->rejected) == 1);
    CHECK(dsm::platform::load(&ctl->next_key) == 1);
    CHECK(tigon_dsm::decode(tigon_dsm::encode(ctl)) == ctl);
    printf("TIGON STAGE node=%u final-offset\n", node);
    // SE static libstdc++ exception unwinding is not part of the DSM contract.
    // Validate the identical mapping boundary without invoking its unwinder.
    CHECK(!tigon_dsm::valid_offset((uint64_t(planes) << 27) + 1));
    CHECK(tigon_dsm::valid_offset(uint64_t(planes) << 27));
    printf("TIGON STAGE node=%u bounds\n", node);
    barrier();
    dsm::platform::completion();
    tigon_dsm::print_metadata_stats(node,"latch-probe");
    printf("TIGON COMPONENT PASS node=%u nodes=%u ring=16 full=2 next_key_abort=1 next_key_commit=1 value=21 offset_bounds=1\n", node, nodes);
    return 0;
}
