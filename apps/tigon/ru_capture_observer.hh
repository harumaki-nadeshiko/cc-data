// Read-only host-triggered snapshots. Included only by isolated Observe.hh.
#include <fstream>
#include <iomanip>
#include <sys/stat.h>
#include "mem/page_table.hh"
namespace gem5::phase3 {
inline void ruCapture(System *system) {
    struct stat st;
    if (::stat("/work/ru-capture.request", &st)) return;
    static time_t last = 0;
    if (last == st.st_mtime) return;
    last = st.st_mtime;
    const auto prefix = std::string("/work/ru-snapshot-") + std::to_string(::getpid()) + "-" + std::to_string(curTick());
    std::ofstream meta(prefix+".txt");
    std::ofstream bytes(prefix+".bin",std::ios::binary);
    uint64_t offset=0;
    std::set<std::pair<Addr,Addr>> seen;
    meta << "TICK " << curTick() << '\n';
    for (auto *tc:system->threads) {
        meta << "THREAD " << tc->cpuId() << ' ' << tc->getProcessPtr()->pid()
             << ' ' << int(tc->status()) << ' ' << tc->getCurrentInstCount()
             << ' ' << std::hex << tc->pcState().instAddr();
        for (unsigned i=0;i<31;++i) meta << ' ' << arg(tc,i);
        meta << ' ' << tc->getReg(ArmISA::int_reg::Spx) << std::dec << '\n';
        auto *process=tc->getProcessPtr();
        std::vector<std::pair<Addr,Addr>> maps;
        process->pTable->getMappings(&maps);
        SETranslatingPortProxy proxy(tc,SETranslatingPortProxy::Never);
        for (const auto &mapping:maps) {
            const auto va=mapping.first,pa=mapping.second;
            // All mapped private memory, plus shared root/metadata/data pages.
            // Exclude unused bulk DSM space; keep page identities explicit.
            const bool shared=va>=0xffff00000000ULL;
            if(shared && (va & 0x7ffffffULL)>=0x80000) continue;
            if(!seen.emplace(va,pa).second) continue;
            if(offset>256ULL*1024*1024) {meta << "CAP_REACHED\n";break;}
            char page[4096];
            if(!proxy.tryReadBlob(va,page,sizeof(page))) {meta << "UNREADABLE " << std::hex << va << std::dec << '\n';continue;}
            bytes.write(page,sizeof(page));
            meta << "PAGE " << std::hex << va << ' ' << pa << std::dec << ' ' << offset << '\n';
            offset+=sizeof(page);
        }
    }
    meta << "END bytes=" << offset << '\n';
    std::cout << "[RU-CAPTURE] prefix=" << prefix << " tick=" << curTick() << " bytes=" << offset << '\n';
}
}
