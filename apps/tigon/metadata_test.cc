// Test the actual upstream packed metadata API under contention, not a clone.
#include "platform.h"
#include "protocol/TwoPLPasha/TwoPLPashaHelper.h"
#include <thread>
#include <vector>
#include <cassert>
static_assert(sizeof(star::TwoPLPashaMetadataShared)==8, "packed ABI changed");
int main(int argc,char **argv) {
    google::InitGoogleLogging(argv[0]);
    tigon_dsm::attach(0,1,false);
    auto *data=new(cxlalloc_malloc(sizeof(star::TwoPLPashaSharedDataSCC)+8))
        star::TwoPLPashaSharedDataSCC;
    auto *m=new(cxlalloc_malloc(sizeof(star::TwoPLPashaMetadataShared)))
        star::TwoPLPashaMetadataShared(data);
    auto offset=tigon_dsm::encode(data);
    uint64_t expected=m->atomic_word.load()+1;
    assert(!m->atomic_word.compare_exchange_strong(expected,0));
    assert(expected==offset);
    data->tid=0;
    std::vector<std::thread> threads;
    for(unsigned i=0;i<4;++i) threads.emplace_back([&,i] {
        for(unsigned r=0;r<500;++r) {
            m->lock();
            assert(m->get_scc_data()==data);
            assert(!m->is_write_locked() && m->get_reader_count()==0);
            m->increase_reader_count();
            assert(m->get_reader_count()==1);
            m->decrease_reader_count();
            m->set_write_locked();
            assert(m->is_write_locked());
            m->set_next_key_real_bit(); m->set_prev_key_real_bit();
            assert(m->get_next_key_real_bit() && m->get_prev_key_real_bit());
            m->clear_next_key_real_bit(); m->clear_prev_key_real_bit();
            ++data->tid;
            m->clear_write_locked();
            m->unlock();
        }
        tigon_dsm::print_metadata_stats(i,"native-contended");
    });
    for(auto &t:threads)t.join();
    assert(data->tid==2000 && m->atomic_word.load()==offset);
    printf("P6 METADATA TEST PASS updates=2000 final_word=offset failed_cas_preserves_word=1 size=8\n");
}
