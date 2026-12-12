#include "apps/tigon/business_barrier.h"
int main(int argc,char **argv) {
    if(argc!=3) return 2;
    tigon_dsm::business_end_barrier(std::strtoul(argv[1],nullptr,10), std::strtoul(argv[2],nullptr,10));
    return 0;
}
