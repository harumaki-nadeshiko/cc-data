#include "framework/iface/Port.hh"
#include <cassert>
#include <chrono>
#include <thread>
#include <sys/stat.h>
#include <unistd.h>
#include <cstdlib>
#include <string>
#include <iostream>
using namespace framework;
int main() {
    auto path="/tmp/p6-idle-"+std::to_string(getpid());
    assert(mkdir(path.c_str(),0700)==0); setenv("UBCC_IPC_DIR",path.c_str(),1);
    PortConfig a,b;
    a.selfRole="gem5"; a.peerRole="ubio"; a.channelName="coherence";
    b.selfRole="ubio"; b.peerRole="gem5"; b.channelName="coherence";
    PortRuntime runtime; runtime.linkLatency=10; runtime.syncInterval=100;
    auto *left=CreatePort(a,runtime),*right=CreatePort(b,runtime);
    assert(left && right);
    uint64_t lt=0,rt=0;
    for(unsigned polls=0;polls<200000 && (lt<1000 || rt<1000);++polls) {
        EmitSync(left,lt); EmitSync(right,rt);
        ReceiveStatus status;
        for(unsigned n=0;n<64;++n) if(!ReceiveMessage(left,lt,&status)) break;
        for(unsigned n=0;n<64;++n) if(!ReceiveMessage(right,rt,&status)) break;
        auto ls=SafeTimestamp(left,lt),rs=SafeTimestamp(right,rt);
        if(ls>lt) lt=ls;
        if(rs>rt) rt=rs;
        std::this_thread::sleep_for(std::chrono::microseconds(1));
    }
    assert(lt>=1000 && rt>=1000);
    DestroyPort(left); DestroyPort(right);
    std::cout<<"pdes_idle_liveness_test PASS ticks="<<lt<<","<<rt<<"\n";
}
