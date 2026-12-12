#include "mem/ruby/protocol/chi/ep/EPBackend.hh"
#include "mem/ruby/protocol/chi/ep/UBAdapter.hh"
std::map<int,gem5::ruby::EPBackend*> ru_ep_instances;
void ru_ep_force_fields(gem5::ruby::EPBackend *p) { (void)p->nodeId(); }
