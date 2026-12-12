#define main ubio_program_main
#include "modules/ubiomodule/ubio_main.cc"
#undef main
int main(){
    uint64_t tick=1;cc::ha::HAController::Config cfg;cfg.directory.bytes=4096;
    cc::ha::HAController controller(cfg);HomeVIHost host(nullptr,nullptr,0,0,tick);
    HomeVIAdapter a(controller,host,0,0,tick,256);
    CoherenceMessage m;m.h.reqId=42;m.h.homeLinePa=4096;m.h.requesterNode=1;
    a.requests[42].orderWire=m;a.writebacks[42].request=m;
    a.pendingHAOutputs.push_back({m,42,false,false,0});
    a.pendingDsmRetries.insert({4096,42});a.pendingTokenRevokes[42]={m,42,10};
    a.expectedResponses[{CoherenceMessageType::ReadResp,1,0,4096,42}]=42;
    a.wireRequests[{1,0,4096,42,HAOperation::Read,1}]=42;
    cc::snapshot::Writer w("ha-test",0,0,false);a.snapshotPending(w);
}
