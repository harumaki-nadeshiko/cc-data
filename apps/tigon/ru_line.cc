// Real-cache two-node byte oracle. Pressure evicts a clean shared target;
// the trace must additionally prove SplitRequired/combined admission coverage.
#include "apps/dsm/dsm.h"
#include <cstdio>
#include <cstdlib>
alignas(4096) static volatile uint64_t privatePressure[(2u<<20)/8];

int main(int argc,char **argv) {
    if (argc!=10) return 2;
    const unsigned node=std::strtoul(argv[1],nullptr,0);
    if (std::strtoul(argv[2],nullptr,0)) return 0;
    const unsigned nodes=std::strtoul(argv[4],nullptr,0),sockets=std::strtoul(argv[5],nullptr,0);
    if (nodes!=2) return 2;
    setvbuf(stdout,nullptr,_IONBF,0);
    auto plane=dsm::platform::se_segment(0,0,nodes,sockets);
    auto remote=dsm::platform::se_segment(1,0,nodes,sockets);
    auto *target=reinterpret_cast<uint8_t*>(remote.base+0x300000);
    auto *signal=reinterpret_cast<uint64_t*>(plane.base+0x200000);
    auto wait=[&](uint64_t value) { while(dsm::platform::load(signal)!=value) dsm::platform::relax(); };
    if (node==0) {
        for (unsigned i=0;i<64;++i) dsm::platform::store_byte(target+i,uint8_t(i^0x5a));
        dsm::platform::store(signal,1);
        wait(2);
        uint64_t sum=0;
        // Read-only pressure; no manual cache/directory mutation or shortcuts.
        for (unsigned offset=0;offset<(2u<<20)/8;offset+=8)
            sum+=privatePressure[offset];
        printf("P6 RU LINE node=0 stage=pressure_done checksum=%lu\n",sum);
        dsm::platform::store_byte(target+7,0xa7);
        dsm::platform::completion();
        printf("P6 RU LINE node=0 stage=store_complete\n");
        dsm::platform::store(signal,3);
        wait(4);
    } else {
        wait(1);
        for (unsigned i=0;i<64;++i) if(dsm::platform::load_byte(target+i)!=uint8_t(i^0x5a)) return 3;
        dsm::platform::store(signal,2);
        wait(3);
        for (unsigned i=0;i<64;++i)
            if(dsm::platform::load_byte(target+i)!=(i==7?0xa7:uint8_t(i^0x5a))) return 4;
        dsm::platform::store(signal,4);
    }
    dsm::platform::completion();
    printf("P6 RU LINE PASS node=%u bytes=64 changed=7 value=167\n",node);
}
