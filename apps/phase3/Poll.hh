#ifndef APPS_PHASE3_POLL_HH
#define APPS_PHASE3_POLL_HH
namespace gem5::phase3 {
inline bool pollCompat(SyscallDesc *desc, ThreadContext *tc) {
    const auto name=desc->name();if(name!="poll"&&name!="ppoll")return false;
    const size_t count=arg(tc,1);const Addr address=arg(tc,0);
    const char *verbosity=std::getenv("P3_POLL_VERBOSE");
    const bool verbose=verbosity&&std::string(verbosity)=="1";
    if(verbose) {
        std::cout<<"[P3-POLL-ARGS] op="<<name<<" pc=0x"<<std::hex<<tc->pcState().instAddr()
                 <<" fds=0x"<<address<<std::dec<<" nfds="<<count;
        if(name=="ppoll") {
            std::cout<<" timeout_ptr=0x"<<std::hex<<arg(tc,2)<<" sigmask=0x"<<arg(tc,3)
                     <<std::dec<<" sigsetsize="<<arg(tc,4);
            if(arg(tc,2)) {int64_t ts[2]{};bool ok=SETranslatingPortProxy(tc).tryReadBlob(arg(tc,2),ts,16);
                std::cout<<" timeout_read="<<ok<<" tv_sec="<<ts[0]<<" tv_nsec="<<ts[1];}
            if(arg(tc,3)) {uint64_t mask=0;bool ok=SETranslatingPortProxy(tc).tryReadBlob(arg(tc,3),&mask,8);
                std::cout<<" sigmask_read="<<ok<<" sigmask_value=0x"<<std::hex<<mask<<std::dec;}
        } else std::cout<<" timeout_ms="<<static_cast<int>(arg(tc,2));
        std::cout<<'\n';
    }
    auto fail=[&](int64_t r){socketReturn(desc,tc,r);return true;};
    if(count>1024)return fail(-EINVAL);
    auto guest=std::make_shared<std::vector<pollfd>>(count);
    if(count&&!SETranslatingPortProxy(tc).tryReadBlob(address,guest->data(),count*sizeof(pollfd)))return fail(-EFAULT);
    if(verbose)for(size_t i=0;i<count;++i)std::cout<<"[P3-POLL-FD] index="<<i<<" fd="<<guest->at(i).fd
        <<" events=0x"<<std::hex<<static_cast<uint16_t>(guest->at(i).events)<<" revents_in=0x"
        <<static_cast<uint16_t>(guest->at(i).revents)<<std::dec<<'\n';
    auto host=std::make_shared<std::vector<pollfd>>(*guest);
    std::vector<std::shared_ptr<HBFDEntry>> entries;
    for(size_t i=0;i<count;++i) {
        auto &g=guest->at(i);g.revents=0;
        if(g.fd<0){host->at(i).fd=-1;continue;}
        auto entry=hostEntry(tc,g.fd);
        if(!entry){g.revents=POLLNVAL;host->at(i).fd=-1;continue;}
        if(!std::dynamic_pointer_cast<SocketFDEntry>(entry))return fail(-ENOSYS);
        const char *legacy=std::getenv("P3_POLL_LEGACY_EVENTS");
        if(legacy&&std::string(legacy)=="1"&&(g.events&~(POLLIN|POLLOUT))) {
            if(verbose)std::cout<<"[P3-POLL-REJECT] reason=legacy_events events=0x"<<std::hex
                               <<static_cast<uint16_t>(g.events)<<std::dec<<'\n';
            return fail(-EINVAL);
        }
        // Linux never rejects events merely for containing output-only bits.
        // Only IN/OUT/PRI are interests in this subset. ERR/HUP/NVAL are
        // returned unconditionally by host poll; other bits are ignored.
        host->at(i).events=g.events&(POLLIN|POLLOUT|POLLPRI);
        entries.push_back(entry);host->at(i).fd=entry->getSimFD();
    }
    Tick timeout=0;bool infinite=false;
    if(name=="poll") {int ms=arg(tc,2);infinite=ms<0;if(!infinite)timeout=static_cast<Tick>(ms)*1000000000ULL;}
    else if(!arg(tc,2))infinite=true;
    else {int64_t ts[2];if(!SETranslatingPortProxy(tc).tryReadBlob(arg(tc,2),ts,16))return fail(-EFAULT);
        if(ts[0]<0||ts[1]<0||ts[1]>=1000000000)return fail(-EINVAL);timeout=ts[0]*1000000000000ULL+ts[1]*1000;}
    struct Wait:std::enable_shared_from_this<Wait>{
        SyscallDesc* desc;ThreadContext* tc;Addr address;Tick deadline;bool infinite,verbose,suspended=false;
        std::shared_ptr<std::vector<pollfd>> host,guest;std::vector<std::shared_ptr<HBFDEntry>> entries;
        void step(){
            int r=::poll(host->data(),host->size(),0),ready=0;
            for(size_t i=0;i<guest->size();++i){guest->at(i).revents|=host->at(i).revents;if(guest->at(i).revents)++ready;}
            if(r<0||ready||(!infinite&&curTick()>=deadline)){
                int64_t result=r<0?-errno:ready;
                if(!SETranslatingPortProxy(tc).tryWriteBlob(address,guest->data(),guest->size()*sizeof(pollfd)))result=-EFAULT;
                if(verbose)for(size_t i=0;i<guest->size();++i)std::cout<<"[P3-POLL-RESULT] op="<<desc->name()
                    <<" fd="<<guest->at(i).fd<<" interest=0x"<<std::hex<<static_cast<uint16_t>(host->at(i).events)
                    <<" revents=0x"<<static_cast<uint16_t>(guest->at(i).revents)<<std::dec<<" result="<<result<<'\n';
                socketReturn(desc,tc,result);if(suspended)tc->activate();return;
            }
            if(!suspended){tc->suspend();suspended=true;}
            auto self=shared_from_this();Tick next=curTick()+1000000;if(!infinite)next=std::min(next,deadline);
            curEventQueue()->schedule(new EventFunctionWrapper([self](){self->step();},"P3Poll",true),next);
        }
    };
    auto w=std::make_shared<Wait>();w->desc=desc;w->tc=tc;w->address=address;w->host=host;w->guest=guest;w->entries=entries;
    w->infinite=infinite;w->verbose=verbose;w->deadline=curTick()+timeout;w->step();return true;
}
} // namespace gem5::phase3
#endif
