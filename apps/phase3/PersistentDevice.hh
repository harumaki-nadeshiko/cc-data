#ifndef APPS_PHASE3_PERSISTENT_DEVICE_HH
#define APPS_PHASE3_PERSISTENT_DEVICE_HH

#include <cerrno>
#include <cstdlib>
#include <functional>
#include <fcntl.h>
#include <iostream>
#include <map>
#include <memory>
#include <set>
#include <string>
#include <sys/stat.h>
#include <unistd.h>
#include <vector>

#include "arch/arm/regs/int.hh"
#include "arch/arm/linux/process.hh"
#include "mem/se_translating_port_proxy.hh"
#include "sim/eventq.hh"
#include "sim/fd_array.hh"
#include "sim/fd_entry.hh"
#include "sim/process.hh"
#include "sim/syscall_desc.hh"

namespace gem5::phase3 {

// One FIFO server per System (one System is one simulated node). No host time
// enters this clock. The opt-in is checked before touching guest state.
class PersistentDevice {
  public:
    static constexpr uint64_t Rate = 380000000;
    static constexpr Tick Flush = 100000000; // 100us at 1ps/tick
    static constexpr unsigned Depth = 64;
    Tick busyUntil = 0;
    unsigned outstanding = 0, peak = 0;
    uint64_t serial = 0, completed = 0, bytes = 0;

    bool submit(ThreadContext *tc, SyscallDesc *desc, uint64_t size,
                bool flush, std::function<SyscallReturn()> execute)
    {
        if (outstanding == Depth) {
            desc->returnInto(tc, SyscallReturn(-EAGAIN));
            std::cout << "[P3-DEVICE-REJECT] outstanding=" << outstanding << '\n';
            return true;
        }
        // Byte-granular POSIX IO remains legal. Charge whole 512B sectors.
        if (size > (UINT64_MAX / 1000000000000ULL) - 512) {
            desc->returnInto(tc, SyscallReturn(-EINVAL));
            return true;
        }
        const uint64_t sectors = (size + 511) / 512;
        const uint64_t charged = sectors * 512;
        const Tick transfer = (charged * 1000000000000ULL + Rate - 1) / Rate;
        const Tick start = std::max(curTick(), busyUntil);
        // A 1ps metadata floor prevents equal-deadline event insertion from
        // reversing FIFO order (e.g. close overtaking a preceding write).
        const Tick end = start + std::max<Tick>(1, transfer + (flush ? Flush : 0));
        busyUntil = end;
        ++outstanding;
        peak = std::max(peak, outstanding);
        const auto id = ++serial;
        const auto issued = curTick();
        tc->suspend();
        auto complete = [this, tc, desc, execute, id, issued, start, end, charged]() {
            // Host IO is executed once, in FIFO completion order. Its wall
            // duration does not alter curTick(). Output copy is part of execute.
            const auto result = execute();
            --outstanding; ++completed; bytes += charged;
            desc->returnInto(tc, result);
            std::cout << "[P3-DEVICE] id=" << id << " op=" << desc->name()
                      << " submit=" << issued << " start=" << start
                      << " complete=" << curTick() << " deadline=" << end
                      << " bytes=" << charged << " result=" << result.encodedValue()
                      << " outstanding=" << outstanding << " peak=" << peak << '\n';
            tc->activate();
        };
        curEventQueue()->schedule(new EventFunctionWrapper(complete, "P3PersistentDevice", true), end);
        return true;
    }
};

inline bool enabled()
{
    const char *value = std::getenv("P3_PERSISTENT_DEVICE");
    return value && std::string(value) == "1";
}

inline uint64_t arg(ThreadContext *tc, unsigned index)
{
    return tc->getReg(ArmISA::intRegClass[index]);
}

} // namespace gem5::phase3
#include "UnixSocket.hh"
#include "Compat.hh"
#include "Poll.hh"
#include "GuestBuffer.hh"
#include "Observe.hh"
namespace gem5::phase3 {

inline bool intercept(SyscallDesc *desc, ThreadContext *tc,
                      std::function<SyscallReturn()> original)
{
    if (!enabled()) return false;
    fatal_if(!dynamic_cast<ArmLinuxProcess64*>(tc->getProcessPtr()),
             "P3 persistent device requires AArch64 Linux SE");
    const auto name = desc->name();
    observeCall(desc, tc);
    if (observing() && name == "clone") {
        const auto result = original();
        std::cout << "[P3-CLONE] tick=" << curTick() << " cpu=" << tc->cpuId()
                  << " pid=" << tc->getProcessPtr()->pid()
                  << " result=" << result.encodedValue() << '\n';
        desc->returnInto(tc, result);
        return true;
    }
    static std::set<std::string> logged;
    if(logged.insert(name).second)std::cout<<"[P3-SYSCALL-FIRST] name="<<name<<" num="<<desc->num()<<" pc=0x"<<std::hex<<tc->pcState().instAddr()<<std::dec<<'\n';
    if(!manifestAllows(name)) {
        std::cout<<"[P3-MANIFEST-DENY] name="<<name<<" num="<<desc->num()<<" pc=0x"<<std::hex<<tc->pcState().instAddr()<<std::dec<<'\n';
        desc->returnInto(tc,SyscallReturn(-ENOSYS));return true;
    }
    if(fdCompat(desc,tc)||pollCompat(desc,tc)||processCompat(desc,tc)||futexCompat(desc,tc))return true;
    if (unixSocket(desc, tc)) return true;
    if (name == "umask") {
        static std::map<int, mode_t> masks;
        auto inserted = masks.emplace(tc->getProcessPtr()->tgid(), 0022);
        const mode_t old = inserted.first->second;
        inserted.first->second = arg(tc, 0) & 0777;
        desc->returnInto(tc, SyscallReturn(old));
        std::cout << "[P3-METADATA] op=umask old=" << old << " new=" << inserted.first->second << '\n';
        return true;
    }
    static const std::set<std::string> allowedMetadata = {"unlinkat", "faccessat", "getdents64", "lseek", "readlinkat", "mkdirat", "fchmodat"};
    if (allowedMetadata.count(name)) {
        const auto result = original();
        desc->returnInto(tc, result);
        std::cout << "[P3-METADATA] op=" << name << " result=" << result.encodedValue() << '\n';
        return true;
    }
    // AArch64 only; reject accidental use with another guest ABI at launch.
    static const std::set<std::string> denied = {
        "io_setup", "io_destroy", "io_submit", "io_cancel", "io_getevents",
        "io_uring_setup", "io_uring_enter", "io_uring_register", "msync",
        "sync_file_range", "sync", "readv", "writev", "preadv", "pwritev",
        "preadv2", "pwritev2", "sendfile64", "splice", "vmsplice", "tee",
        "truncate", "truncate64", "renameat2", "statx",
        "_llseek", "getdents", "access",
        "mkdir", "rmdir", "unlink", "link", "linkat",
        "symlink", "symlinkat", "readlink", "fstatfs", "fstatfs64",
        "flock", "fchmod", "chmod",
        "fchown", "fchownat", "chown", "utimensat", "utime", "utimes"
    };
    if (denied.count(name)) {
        desc->returnInto(tc, SyscallReturn(-ENOSYS));
        std::cout << "[P3-ENOSYS] op=" << name << " pc=0x" << std::hex
                  << tc->pcState().instAddr() << std::dec << '\n';
        return true;
    }
    if (name == "mmap" || name == "mmap2") {
        // ELF loader mappings are code-loading, not a database file IO path.
        // Data-file mmap is unavailable: no silent zero-time writeback bypass.
        const bool anonymous = arg(tc, 3) & 0x20;
        const bool loader = tc->getProcessPtr()->interpImage.contains(tc->pcState().instAddr());
        const bool readOnly = !(arg(tc,2)&2);
        if (!anonymous && !loader && !readOnly) {
            desc->returnInto(tc, SyscallReturn(-ENOSYS));
            std::cout << "[P3-ENOSYS] op=file_mmap\n";
            return true;
        }
    }
    if (name == "fcntl" || name == "fcntl64" || name == "ioctl" || name == "dup" || name == "dup2" || name == "dup3") {
        const int fd = static_cast<int>(arg(tc, 0));
        if (fd < 0 || fd >= tc->getProcessPtr()->fds->getSize()) {
            desc->returnInto(tc, SyscallReturn(-EBADF));
            return true;
        }
        auto entry = std::dynamic_pointer_cast<FileFDEntry>((*tc->getProcessPtr()->fds)[static_cast<int>(arg(tc, 0))]);
        if (entry && static_cast<int>(arg(tc, 0)) > 2) {
            desc->returnInto(tc, SyscallReturn(-ENOSYS));
            std::cout << "[P3-ENOSYS] op=" << name << " pc=0x" << std::hex
                      << tc->pcState().instAddr() << std::dec
                      << " fd=" << fd << " tick=" << curTick() << '\n';
            return true;
        }
    }
    static std::map<System*, std::unique_ptr<PersistentDevice>> devices;
    auto device = [&]() -> PersistentDevice& {
        auto &ptr = devices[tc->getSystemPtr()];
        if (!ptr) {
            ptr = std::make_unique<PersistentDevice>();
            std::cout << "[P3-DEVICE-MANIFEST] rate=" << PersistentDevice::Rate
                      << " flush_ps=" << PersistentDevice::Flush << " depth=64 sector=512\n";
        }
        return *ptr;
    };
    const bool input = name == "read" || name == "pread64";
    const bool output = name == "write" || name == "pwrite64";
    const bool flush = name == "fsync" || name == "fdatasync";
    static const std::set<std::string> fdMetadata = {"close", "fallocate", "ftruncate", "ftruncate64", "fstat", "fstat64"};
    if (input || output || flush || fdMetadata.count(name)) {
        int fd = static_cast<int>(arg(tc, 0));
        if (fd < 0 || fd >= tc->getProcessPtr()->fds->getSize()) {
            desc->returnInto(tc, SyscallReturn(-EBADF));
            return true;
        }
        auto entry = std::dynamic_pointer_cast<FileFDEntry>((*tc->getProcessPtr()->fds)[fd]);
        if (!entry) {
            if (flush || name == "pread64" || name == "pwrite64") {
                desc->returnInto(tc, SyscallReturn(-EBADF));
                return true;
            }
            return false; // pipes/console retain non-storage SE semantics
        }
        struct stat st;
        if (::fstat(entry->getSimFD(), &st)) {
            desc->returnInto(tc, SyscallReturn(-errno));
            return true;
        }
        if (flush && !S_ISREG(st.st_mode) && !S_ISDIR(st.st_mode)) {
            desc->returnInto(tc, SyscallReturn(-EINVAL));
            return true;
        }
        if ((!S_ISREG(st.st_mode) && !(flush && S_ISDIR(st.st_mode))) || fd <= 2)
            return false;
        const int host = entry->getSimFD();
        if (input || output) {
            const uint64_t size = arg(tc, 2), address = arg(tc, 1);
            const auto offset = static_cast<off_t>(arg(tc, 3));
            // POSIX permits arbitrary byte counts. Bound memory, return an
            // explicit error rather than silently bypassing a large request.
            if (size > (16ULL << 20)) {
                desc->returnInto(tc, SyscallReturn(-EINVAL));
                return true;
            }
            void *allocated = nullptr;
            if (posix_memalign(&allocated, 4096, std::max<uint64_t>(size, 4096))) {
                desc->returnInto(tc, SyscallReturn(-ENOMEM));
                return true;
            }
            std::shared_ptr<uint8_t> buffer(static_cast<uint8_t*>(allocated), std::free);
            if (output && size && !readGuestBuffer(tc,name,fd,offset,address,buffer.get(),size)) {
                desc->returnInto(tc, SyscallReturn(-EFAULT));
                return true;
            }
            const bool positioned = name == "pread64" || name == "pwrite64";
            auto execute = [tc, entry, host, size, address, offset, buffer, input, positioned]() -> SyscallReturn {
                ssize_t result;
                if (input)
                    result = positioned ? ::pread(host, buffer.get(), size, offset) : ::read(host, buffer.get(), size);
                else
                    result = positioned ? ::pwrite(host, buffer.get(), size, offset) : ::write(host, buffer.get(), size);
                if (result < 0) return -errno;
                if (input && result && !SETranslatingPortProxy(tc).tryWriteBlob(address, buffer.get(), result))
                    return -EFAULT;
                return result;
            };
            // O_SYNC/O_DSYNC add the same modeled persistence service.
            const bool sync = output && (entry->getFlags() & (O_SYNC | O_DSYNC));
            return device().submit(tc, desc, size, sync, execute);
        }
        if (flush) {
            return device().submit(tc, desc, 0, true, [host, entry]() -> SyscallReturn {
                // Deliberately use host fsync for both guest persistence calls.
                int result = ::fsync(host);
                return result < 0 ? -errno : 0;
            });
        }
        return device().submit(tc, desc, 0, false, original);
    }
    static const std::set<std::string> pathMetadata = {
        "open", "openat", "rename", "renameat", "stat", "stat64", "fstatat64", "newfstatat"
    };
    if (pathMetadata.count(name)) return device().submit(tc, desc, 0, false, original);
    return false; // non-storage syscalls (threads/memory/clocks/etc.) unchanged
}
} // namespace gem5::phase3
#endif
