#include "platform.h"
#include "common/MPSCRingBuffer.h"
#include <thread>
#include <vector>
struct Item { uint64_t producer,sequence,checksum; };
int main(int argc,char **argv) {
    google::InitGoogleLogging(argv[0]);
    tigon_dsm::attach(0,1,false);
    star::Context context; context.enable_scc=false;star::cxl_memory.init(context);
    auto *q=new(cxlalloc_malloc(sizeof(star::MPSCRingBuffer))) star::MPSCRingBuffer(128,8);
    std::vector<std::thread> producers;
    for(uint64_t p=0;p<3;++p) producers.emplace_back([=]{
        for(uint64_t i=1;i<=1000;++i) {
            Item v{p,i,p^i^0x123456};
            q->send(reinterpret_cast<char*>(&v),sizeof(v));
        }
    });
    uint64_t expected[3]{};
    for(unsigned k=0;k<3000;++k) {
        Item v{};
        while(!q->recv(reinterpret_cast<char*>(&v),sizeof(v)))std::this_thread::yield();
        CHECK(v.producer<3);CHECK(v.sequence==++expected[v.producer]);
        CHECK(v.checksum==(v.producer^v.sequence^0x123456));
    }
    for(auto &t:producers)t.join();
    q->p6_quiescent_check(0);
    printf("P6 RING NATIVE PASS producers=3 messages=3000 capacity=8 per_producer_order=1 checksum=1\n");
}
