#ifndef APPS_PHASE3_COMPAT_HH
#define APPS_PHASE3_COMPAT_HH
#include "arch/arm/linux/linux.hh"
#include "sim/syscall_emul.hh"
#include "sim/system.hh"
#include <fstream>
#include <sstream>

namespace gem5::phase3 {
inline bool manifestAllows(const std::string &name) {
    static const std::set<std::string> accepted = [] {
        const char *path = std::getenv("P3_SYSCALL_ALLOW");
        fatal_if(!path, "P3 requires validated syscall manifest allow file");
        std::ifstream in(path); fatal_if(!in, "Cannot read P3 manifest allow file");
        std::set<std::string> out; std::string word;
        while (in >> word) out.insert(word);
        return out;
    }();
    return accepted.count(name);
}
inline std::shared_ptr<HBFDEntry> hostEntry(ThreadContext *tc, int fd) {
    if (fd < 0 || fd >= tc->getProcessPtr()->fds->getSize()) return nullptr;
    return std::dynamic_pointer_cast<HBFDEntry>((*tc->getProcessPtr()->fds)[fd]);
}
inline int hostFlags(int flags) {
    int result = 0;
    for (const auto &pair : ArmLinux64::openFlagTable) if (flags & pair.first) result |= pair.second;
    return result;
}
inline int guestFlags(int flags) {
    int result = flags & O_ACCMODE;
    for (const auto &pair : ArmLinux64::openFlagTable) if (pair.second && (flags & pair.second) == pair.second) result |= pair.first;
    return result;
}
inline int duplicate(ThreadContext *tc, int oldfd, int newfd, int minimum, bool cloexec) {
    auto p = tc->getProcessPtr(); auto old = hostEntry(tc, oldfd);
    if (!old) return -EBADF;
    if (newfd == oldfd) return -EINVAL;
    if (newfd < 0) {
        if (minimum < 0 || minimum >= p->fds->getSize()) return -EINVAL;
        for (newfd = minimum; newfd < p->fds->getSize() && (*p->fds)[newfd]; ++newfd) {}
    }
    if (newfd >= p->fds->getSize()) return -EMFILE;
    int host = ::dup(old->getSimFD()); if (host < 0) return -errno;
    auto copy = std::dynamic_pointer_cast<HBFDEntry>(old->clone());
    copy->setSimFD(host); copy->setCOE(cloexec);
    auto socket = std::dynamic_pointer_cast<SocketFDEntry>(old);
    auto newSocket = std::dynamic_pointer_cast<SocketFDEntry>(copy);
    if (socket) socketStates()[newSocket] = socketStates()[socket];
    if ((*p->fds)[newfd]) p->fds->closeFDEntry(newfd);
    p->fds->setFDEntry(newfd, copy); return newfd;
}
inline bool fdCompat(SyscallDesc *desc, ThreadContext *tc) {
    auto name = desc->name();
    if (name != "dup" && name != "dup3" && name != "fcntl" && name != "fcntl64" && name != "ioctl") return false;
    const int fd = arg(tc,0); auto entry = hostEntry(tc,fd);
    int64_t result = -EBADF;
    if (entry) {
        int host = entry->getSimFD();
        if (name == "dup") result = duplicate(tc,fd,-1,0,false);
        else if (name == "dup3") {
            int flags = arg(tc,2), next = arg(tc,1);
            result = flags & ~O_CLOEXEC ? -EINVAL : next < 0 ? -EBADF : duplicate(tc,fd,next,0,flags & O_CLOEXEC);
        } else if (name == "ioctl") result = -ENOTTY;
        else {
            int command = arg(tc,1), value = arg(tc,2);
            switch (command) {
              case F_GETFD: result = entry->getCOE() ? FD_CLOEXEC : 0; break;
              case F_SETFD: entry->setCOE(value & FD_CLOEXEC); result = 0; break;
              case F_DUPFD: case F_DUPFD_CLOEXEC: result = duplicate(tc,fd,-1,value,command==F_DUPFD_CLOEXEC); break;
              case F_GETFL: {
                int flags = ::fcntl(host,F_GETFL);
                if (std::dynamic_pointer_cast<SocketFDEntry>(entry)) flags = (flags & ~O_NONBLOCK) | (entry->getFlags() & O_NONBLOCK);
                result = flags < 0 ? -errno : guestFlags(flags); break;
              }
              case F_SETFL: {
                int flags = hostFlags(value);
                auto socket = std::dynamic_pointer_cast<SocketFDEntry>(entry);
                result = ::fcntl(host,F_SETFL, flags | (socket ? O_NONBLOCK : 0));
                if (result < 0) result = -errno;
                else {
                    entry->setFlags(flags);
                    // Duplicates share host open-file flags and offsets. Keep
                    // guest nonblocking metadata coherent for socket aliases.
                    if (socket) for (auto &kv : socketStates()) {
                        if (kv.second.identity == socketStates()[socket].identity) kv.first->setFlags(flags);
                    }
                }
                break;
              }
              case F_SETLK: {
                struct GuestLock { int16_t type, whence; int32_t pad; int64_t start,len; int32_t pid,pad2; } value{};
                if (!SETranslatingPortProxy(tc).tryReadBlob(arg(tc,2), &value,sizeof(value))) result=-EFAULT;
                else { flock lock{}; lock.l_type=value.type;lock.l_whence=value.whence;lock.l_start=value.start;lock.l_len=value.len;
                    int r=::fcntl(host,F_SETLK,&lock); result=r<0?-errno:r; }
                break;
              }
              default: result = -EINVAL;
            }
        }
    }
    socketReturn(desc,tc,result); return true;
}

inline void delayedReturn(SyscallDesc *desc, ThreadContext *tc, Tick tick, int64_t result) {
    tc->suspend();
    curEventQueue()->schedule(new EventFunctionWrapper([desc,tc,result]() {
        desc->returnInto(tc,SyscallReturn(result)); tc->activate();
    },"P3Sleep",true),std::max(curTick()+1,tick));
}
struct SignalWait { SyscallDesc *desc; ThreadContext *tc; uint64_t mask; Addr info; bool done=false; };
inline auto &signalWaits() { static std::vector<std::shared_ptr<SignalWait>> waits; return waits; }
inline bool processCompat(SyscallDesc *desc,ThreadContext *tc) {
    auto n=desc->name(); auto proxy=SETranslatingPortProxy(tc);
    auto finish=[&](int64_t r){desc->returnInto(tc,SyscallReturn(r)); return true;};
    if(n=="prctl") {
        static std::map<int,std::string> names;
        switch(arg(tc,0)) {
          case 15: { char name[16]{}; if(!proxy.tryReadBlob(arg(tc,1),name,16))return finish(-EFAULT);names[tc->getProcessPtr()->pid()]=std::string(name,strnlen(name,16)); return finish(0); }
          case 16: { char name[16]{};std::strncpy(name,names[tc->getProcessPtr()->pid()].c_str(),15);return finish(proxy.tryWriteBlob(arg(tc,1),name,16)?0:-EFAULT); }
          case 3:return finish(1); case 4:case 38:return finish(0);case 39:return finish(0);
          case 23:return finish(arg(tc,1)<38?0:-EINVAL);
          default:return finish(-EINVAL);
        }
    }
    if(n=="getpriority"||n=="setpriority") {
        static std::map<int,int> priorities; int who=arg(tc,1);if(!who)who=tc->getProcessPtr()->pid();
        if(n=="setpriority") {priorities[who]=std::max(-20,std::min(19,static_cast<int>(arg(tc,2))));return finish(0);}
        return finish(20-priorities[who]); // Linux raw syscall encodes 20-nice
    }
    if(n=="capget") {uint32_t header[2];if(!proxy.tryReadBlob(arg(tc,0),header,sizeof(header)))return finish(-EFAULT);
        uint32_t data[6]{};return finish(!arg(tc,1)||proxy.tryWriteBlob(arg(tc,1),data,sizeof(data))?0:-EFAULT);}
    if(n=="statfs"||n=="statfs64") {
        std::string path;if(!proxy.tryReadString(path,arg(tc,0)))return finish(-EFAULT);
        path=tc->getProcessPtr()->checkPathRedirect(path);struct statfs value{};
        if(::statfs(path.c_str(),&value))return finish(-errno);
        // Linux aarch64 statfs: 64-bit fields, fsid as two 32-bit words.
        struct GuestStatfs {int64_t type,bsize;uint64_t blocks,bfree,bavail,files,ffree;int32_t fsid[2];int64_t namelen,frsize,flags,spare[4];} out{};
        out.type=value.f_type;out.bsize=value.f_bsize;out.blocks=value.f_blocks;out.bfree=value.f_bfree;out.bavail=value.f_bavail;out.files=value.f_files;out.ffree=value.f_ffree;
        std::memcpy(out.fsid,&value.f_fsid,8);out.namelen=value.f_namelen;out.frsize=value.f_frsize;out.flags=value.f_flags;
        return finish(proxy.tryWriteBlob(arg(tc,1),&out,sizeof(out))?0:-EFAULT);
    }
    if(n=="clock_nanosleep") {
        int64_t ts[2];if(!proxy.tryReadBlob(arg(tc,2),ts,sizeof(ts)))return finish(-EFAULT);
        if(ts[0]<0||ts[1]<0||ts[1]>=1000000000)return finish(-EINVAL);
        Tick duration=ts[0]*1000000000000ULL+ts[1]*1000;
        if(arg(tc,1)&1) {
            Tick epoch=arg(tc,0)==0?1000000000ULL*1000000000000ULL:0;
            duration=duration>epoch?duration-epoch:0;
        }else duration+=curTick();
        delayedReturn(desc,tc,duration,0);return true;
    }
    if(n=="rt_sigtimedwait") {
        auto w=std::make_shared<SignalWait>();w->desc=desc;w->tc=tc;w->info=arg(tc,1);
        if(!proxy.tryReadBlob(arg(tc,0),&w->mask,8))return finish(-EFAULT);
        signalWaits().push_back(w);tc->suspend();
        if(arg(tc,2)) {int64_t ts[2];if(!proxy.tryReadBlob(arg(tc,2),ts,16)){tc->activate();return finish(-EFAULT);}
            curEventQueue()->schedule(new EventFunctionWrapper([w](){if(!w->done){w->done=true;w->desc->returnInto(w->tc,SyscallReturn(-EAGAIN));w->tc->activate();}},"P3SignalTimeout",true),curTick()+std::max<Tick>(1,ts[0]*1000000000000ULL+ts[1]*1000));}
        return true;
    }
    if(n=="tgkill") {
        const int signal=arg(tc,2);if(!signal)return finish(0);
        for(auto &w:signalWaits())if(!w->done&&w->tc->getProcessPtr()->tgid()==static_cast<int>(arg(tc,0))&&(w->mask&(1ULL<<(signal-1)))) {
            w->done=true;if(w->info){uint8_t info[128]{};std::memcpy(info,&signal,4);SETranslatingPortProxy(w->tc).tryWriteBlob(w->info,info,128);}
            w->desc->returnInto(w->tc,SyscallReturn(signal));w->tc->activate();return finish(0);
        }
        // Preserve stock supported SIGABRT behavior; other unsupported signal
        // delivery is explicit, never reported as having run a guest handler.
        if(signal==6)return false; return finish(-EINVAL);
    }
    return false;
}

inline bool futexCompat(SyscallDesc *desc,ThreadContext *tc) {
    if(desc->name()!="futex")return false;
    struct Wait {ThreadContext*tc;SyscallDesc*desc;Addr address;int tgid;uint32_t mask;bool done=false;};
    static std::vector<std::shared_ptr<Wait>> waiters;
    const Addr address=arg(tc,0);int operation=arg(tc,1)&127;int count=arg(tc,2);
    const Addr timeout=arg(tc,3);const uint32_t mask=arg(tc,5);
    auto finish=[&](int64_t value){desc->returnInto(tc,SyscallReturn(value));return true;};
    if(operation==0||operation==9){
        int value;if(!SETranslatingPortProxy(tc).tryReadBlob(address,&value,4))return finish(-EFAULT);
        if(value!=count)return finish(-EAGAIN);
        if(timeout){int64_t ts[2];if(!SETranslatingPortProxy(tc).tryReadBlob(timeout,ts,16))return finish(-EFAULT);
            Tick deadline=ts[0]*1000000000000ULL+ts[1]*1000;
            if(operation==0)deadline+=curTick();
            else if(arg(tc,1)&256){Tick epoch=1000000000ULL*1000000000000ULL;deadline=deadline>epoch?deadline-epoch:0;}
            if(deadline<=curTick())return finish(-ETIMEDOUT);
            auto w=std::make_shared<Wait>(Wait{tc,desc,address,tc->getProcessPtr()->tgid(),operation==9?mask:UINT32_MAX,false});
            waiters.push_back(w);tc->suspend();
            curEventQueue()->schedule(new EventFunctionWrapper([w](){if(!w->done){w->done=true;w->desc->returnInto(w->tc,SyscallReturn(-ETIMEDOUT));w->tc->activate();}},"P3FutexTimeout",true),deadline);return true;
        }
    }
    int woken=0;
    if(operation==1||operation==10)for(auto &w:waiters)if(!w->done&&woken<count&&w->address==address&&w->tgid==tc->getProcessPtr()->tgid()&&(operation==1||(w->mask&mask))){
        w->done=true;++woken;w->desc->returnInto(w->tc,SyscallReturn(0));w->tc->activate();}
    waiters.erase(std::remove_if(waiters.begin(),waiters.end(),[](const auto&w){return w->done;}),waiters.end());
    const auto result=futexFunc<ArmLinux64>(desc,tc,VPtr<>(address,tc),arg(tc,1),count-woken,arg(tc,3),VPtr<>(arg(tc,4),tc),arg(tc,5));
    return finish(result.encodedValue()+woken);
}
} // namespace gem5::phase3
#endif
