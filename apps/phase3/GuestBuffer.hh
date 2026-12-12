#ifndef APPS_PHASE3_GUEST_BUFFER_HH
#define APPS_PHASE3_GUEST_BUFFER_HH
#include "sim/mem_state.hh"
namespace gem5::phase3 {
inline bool ioVerbose() {
    const char *v = std::getenv("P3_IO_VERBOSE");
    return v && std::string(v) == "1";
}
inline bool readGuestBuffer(ThreadContext *tc, const std::string &name, int fd,
                            off_t offset, Addr address, uint8_t *host, size_t size)
{
    auto *process = tc->getProcessPtr();
    auto &mem = *process->memState;
    auto proxy = SETranslatingPortProxy(tc);
    const char *setting = std::getenv("P3_IO_FAULT_IN");
    const bool repair = !setting || std::string(setting) != "0";
    const bool initial = proxy.tryReadBlob(address, host, size);
    if (ioVerbose() || !initial)
        std::cout << "[P3-IO-COPY] name=" << name << " fd=" << fd << " offset=" << offset
                  << " size=" << size << " va=0x" << std::hex << address
                  << " pc=0x" << tc->pcState().instAddr() << std::dec
                  << " tryReadBlob=" << initial << " repair=" << repair << '\n';
    if (initial) return true;
    if (size && address > UINT64_MAX - size) return false;
    const auto pageSize = process->pTable->pageSize();
    for (size_t copied = 0; copied < size;) {
        const Addr va = address + copied;
        const Addr page = process->pTable->pageAlign(va);
        const size_t length = std::min<size_t>(size - copied, pageSize - (va-page));
        if (!proxy.tryReadBlob(va, host + copied, length)) {
            Addr begin=0,end=0; std::string region="unmapped"; bool backed=false;
            const bool reserved=mem.inspectRegion(va,begin,end,region,backed);
            const bool pteBefore=process->pTable->lookup(page)!=nullptr;
            const bool stack=va>=mem.getStackMin()&&va<mem.getStackBase();
            std::cout << "[P3-IO-PAGE] va=0x" << std::hex << va << " page=0x" << page
                      << " region_begin=0x" << begin << " region_end=0x" << end << std::dec
                      << " pte_before=" << pteBefore << " reserved=" << reserved
                      << " name=" << region << " file_backed=" << backed << " stack=" << stack;
            bool fixed=false, allocated=false;
            // Never allocate arbitrary invalid guest addresses. fixupFault is
            // permitted only inside a known VMA/current stack, and owns the
            // file-backed fillMemPages path. No zero-fill bypass for files.
            if (repair && !pteBefore && (reserved || stack)) {
                fixed=process->fixupFault(va);
                if (!fixed && reserved && !backed &&
                    (region=="anon" || region=="[heap]" || region=="heap")) {
                    process->allocateMem(page,pageSize);
                    allocated=process->pTable->lookup(page)!=nullptr;
                }
            }
            const bool result=proxy.tryReadBlob(va,host+copied,length);
            std::cout << " fixup_attempt=" << (repair&&!pteBefore&&(reserved||stack))
                      << " fixup_result=" << fixed << " allocate_fallback=" << allocated
                      << " pte_after=" << (process->pTable->lookup(page)!=nullptr)
                      << " retry=" << result << '\n';
            if (!result) return false;
        }
        copied+=length;
    }
    if(ioVerbose())std::cout<<"[P3-IO-COPY-RECOVERED] name="<<name<<" size="<<size<<'\n';
    return true;
}
} // namespace gem5::phase3
#endif
