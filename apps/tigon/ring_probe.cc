// Two independent SE nodes exercise the upstream ring with continuous polling.
#include "platform.h"
#include "common/MPSCRingBuffer.h"
#include <cstdio>
struct Packet { uint64_t sequence,type,check; };
int main(int argc,char **argv) {
    google::InitGoogleLogging(argv[0]); FLAGS_minloglevel=2;
    unsigned node=std::stoul(argv[1]);
    if(std::stoul(argv[2]))return 0;
    tigon_dsm::attach(node,2,true);
    star::Context context; context.enable_scc=false;
    star::cxl_memory.init(context);
    setvbuf(stdout,nullptr,_IONBF,0);
    if(node==0) {
        auto *q=new(cxlalloc_malloc(sizeof(star::MPSCRingBuffer))) star::MPSCRingBuffer(128,8);
        cxlalloc_set_root(9,q);
    }
    star::MPSCRingBuffer *q;
    while(!(q=static_cast<star::MPSCRingBuffer*>(cxlalloc_get_root(9))))tigon_dsm::relax();
    for(uint64_t i=1;i<=19;++i) {
        // 16 data messages, then STOP=3, ACK=2, STATISTICS=0.
        uint64_t type=i<=16?4:i==17?3:i==18?2:0;
        Packet p{i,type,i^type^0x1234};
        if(node==1) {
            printf("P6 RING_PROBE send_begin=%lu type=%lu\n",i,type);
            q->send(reinterpret_cast<char*>(&p),sizeof(p));
            printf("P6 RING_PROBE send_done=%lu\n",i);
        } else {
            Packet got{};
            while(!q->recv(reinterpret_cast<char*>(&got),sizeof(got)))tigon_dsm::relax();
            CHECK(got.sequence==i && got.type==type && got.check==p.check);
            printf("P6 RING_PROBE received=%lu type=%lu\n",i,type);
        }
    }
    if(node==0) {
        CHECK(q->size()==0);
        cxlalloc_set_root(10,q);
    } else while(!cxlalloc_get_root(10))tigon_dsm::relax();
    dsm::platform::completion();
    printf("P6 RING_PROBE PASS node=%u messages=19 remaining=0\n",node);
}
