#ifndef APPS_PHASE3_OBSERVE_HH
#define APPS_PHASE3_OBSERVE_HH

// Opt-in diagnostics only. No scheduling or architectural state changes.
#include "sim/system.hh"
namespace gem5::phase3 {
inline bool observing() {
    static bool value = std::getenv("P3_OBSERVE") != nullptr;
    return value;
}
struct ObservedCall { std::string name; Tick tick; uint64_t args[6]; };
inline auto &observedCalls() {
    static std::map<ThreadContext *, ObservedCall> calls;
    return calls;
}
inline void observeThreads(System *system) {
    std::cout << "[P3-THREAD-SAMPLE] tick=" << curTick() << '\n';
    for (auto *tc : system->threads) {
        auto &call = observedCalls()[tc];
        std::cout << "[P3-THREAD] cpu=" << tc->cpuId()
                  << " pid=" << tc->getProcessPtr()->pid()
                  << " status=" << static_cast<int>(tc->status())
                  << " insts=" << tc->getCurrentInstCount()
                  << " pc=0x" << std::hex << tc->pcState().instAddr()
                  << " lr=0x" << arg(tc,30) << " x0=0x" << arg(tc,0)
                  << std::dec << " syscall=" << call.name
                  << " syscall_tick=" << call.tick;
        for (int i=0; i<6; ++i)
            std::cout << " a" << i << "=0x" << std::hex << call.args[i] << std::dec;
        std::cout << '\n';
        const Addr pc = tc->pcState().instAddr();
        if (pc >= 0x1260420 && pc < 0x12605c0) {
            uint64_t str[4]{};
            bool ok = SETranslatingPortProxy(tc).tryReadBlob(arg(tc,22), str, sizeof(str));
            std::cout << "[P3-UNESCAPE] tick=" << curTick() << " cpu=" << tc->cpuId()
                      << " pc=0x" << std::hex << pc;
            for (int i=19; i<=30; ++i)
                std::cout << " x" << std::dec << i << "=0x" << std::hex << arg(tc,i);
            std::cout << " read=" << ok;
            for (int i=0; i<4; ++i) std::cout << " str" << i << "=0x" << str[i];
            std::cout << std::dec << '\n';
        }
    }
    std::cout.flush();
    curEventQueue()->schedule(new EventFunctionWrapper([system]() {
        observeThreads(system);
    }, "P3Observe", true), curTick()+1000000000ULL);
}
inline void observeCall(SyscallDesc *desc, ThreadContext *tc) {
    if (!observing()) return;
    static bool started = false;
    if (!started) {
        started = true;
        auto *system = tc->getSystemPtr();
        curEventQueue()->schedule(new EventFunctionWrapper([system]() {
            observeThreads(system);
        }, "P3Observe", true), curTick()+1000000000ULL);
    }
    auto &call = observedCalls()[tc];
    call.name = desc->name(); call.tick = curTick();
    for (int i=0; i<6; ++i) call.args[i] = arg(tc,i);
}
}
#endif
