#ifndef APPS_PHASE3_UNIX_SOCKET_HH
#define APPS_PHASE3_UNIX_SOCKET_HH
#include <poll.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <cstring>

namespace gem5::phase3 {

// Host descriptors are ALWAYS nonblocking. Guest blocking is represented by
// suspended contexts and gem5 events, never a blocking host syscall or spin.
struct UnixSocketState {
    Tick receiveTimeout = 0, sendTimeout = 0;
    uint64_t identity = 0;
};
inline std::map<std::shared_ptr<SocketFDEntry>, UnixSocketState,
                std::owner_less<std::shared_ptr<SocketFDEntry>>> &socketStates()
{
    static std::map<std::shared_ptr<SocketFDEntry>, UnixSocketState,
                    std::owner_less<std::shared_ptr<SocketFDEntry>>> states;
    return states;
}

inline void socketReturn(SyscallDesc *desc, ThreadContext *tc, int64_t result)
{
    std::cout << "[P3-UNIX] op=" << desc->name() << " pc=0x" << std::hex
              << tc->pcState().instAddr() << std::dec << " tick=" << curTick()
              << " result=" << result << '\n';
    desc->returnInto(tc, SyscallReturn(result));
}

inline void socketWait(SyscallDesc *desc, ThreadContext *tc, int host, short events,
                       Tick timeout, std::function<int64_t()> execute)
{
    struct Wait : std::enable_shared_from_this<Wait> {
        SyscallDesc *desc; ThreadContext *tc; int host; short events;
        Tick deadline; std::function<int64_t()> execute;
        void step() {
            pollfd p{host, events, 0};
            const int ready = ::poll(&p, 1, 0);
            if (ready < 0 || ready || (deadline && curTick() >= deadline)) {
                int64_t result = ready < 0 ? -errno : ready ? execute() : -EAGAIN;
                if (result != -EAGAIN || (deadline && curTick() >= deadline) || (p.revents & (POLLERR | POLLHUP | POLLNVAL))) {
                    socketReturn(desc, tc, result); tc->activate(); return;
                }
            }
            auto self = shared_from_this();
            Tick next = curTick() + 1000000; // 1us simulated poll interval
            if (deadline) next = std::min(next, deadline);
            curEventQueue()->schedule(new EventFunctionWrapper([self]() { self->step(); }, "P3UnixReady", true), next);
        }
    };
    auto wait = std::make_shared<Wait>();
    wait->desc = desc; wait->tc = tc; wait->host = host; wait->events = events;
    wait->deadline = timeout ? curTick() + timeout : 0; wait->execute = execute;
    tc->suspend();
    std::cout << "[P3-UNIX-WAIT] op=" << desc->name() << " tick=" << curTick() << '\n';
    wait->step();
}

inline bool unixSocket(SyscallDesc *desc, ThreadContext *tc)
{
    const std::string name = desc->name();
    auto p = tc->getProcessPtr();
    auto proxy = SETranslatingPortProxy(tc);
    const int fd = static_cast<int>(arg(tc, 0));
    if (name == "socket") {
        const int domain = fd, type = arg(tc, 1), protocol = arg(tc, 2);
        std::cout << "[P3-UNIX-SOCKET] domain=" << domain << " type=" << type
                  << " protocol=" << protocol << '\n';
        if (domain == AF_INET && (type & 0xf) == SOCK_DGRAM && protocol == 0) {
            int host = ::open("/dev/null", O_RDWR | O_CLOEXEC);
            auto probe = std::make_shared<SocketFDEntry>(host, AF_INET, SOCK_DGRAM, 0);
            socketStates()[probe].identity = static_cast<uint64_t>(host)+1;
            socketReturn(desc,tc,p->fds->allocFD(probe));return true;
        }
        if (domain != AF_UNIX) { socketReturn(desc, tc, -EAFNOSUPPORT); return true; }
        if ((type & 0xf) != SOCK_STREAM || protocol) { socketReturn(desc, tc, -EPROTONOSUPPORT); return true; }
        if (type & ~(SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC)) { socketReturn(desc, tc, -EINVAL); return true; }
        const int host = ::socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
        if (host < 0) { socketReturn(desc, tc, -errno); return true; }
        auto entry = std::make_shared<SocketFDEntry>(host, AF_UNIX, SOCK_STREAM, 0, type & SOCK_CLOEXEC);
        entry->setFlags(type & SOCK_NONBLOCK ? O_NONBLOCK : 0);
        socketStates()[entry] = {};
        socketStates()[entry].identity = static_cast<uint64_t>(host)+1;
        socketReturn(desc, tc, p->fds->allocFD(entry)); return true;
    }
    static const std::set<std::string> unsupported = {"sendmsg", "recvmsg", "sendmmsg", "recvmmsg", "socketpair"};
    if (unsupported.count(name)) { socketReturn(desc, tc, -ENOSYS); return true; }
    auto entry = fd >= 0 && fd < p->fds->getSize() ?
        std::dynamic_pointer_cast<SocketFDEntry>((*p->fds)[fd]) : nullptr;
    static const std::set<std::string> calls = {"bind", "listen", "accept", "accept4", "connect", "getsockname", "setsockopt",
        "read", "write", "sendto", "recvfrom", "close", "shutdown"};
    if (!entry) {
        if (calls.count(name) && name != "read" && name != "write" && name != "close") {
            socketReturn(desc, tc, -EBADF); return true;
        }
        return false;
    }
    if (!calls.count(name)) return false;
    const int host = entry->getSimFD();
    if (name == "close") {
        socketStates().erase(entry);
        socketReturn(desc, tc, p->fds->closeFDEntry(fd)); return true;
    }
    if (entry->_domain != AF_UNIX) {socketReturn(desc,tc,-EOPNOTSUPP);return true;}
    if (name == "shutdown") {int r=::shutdown(host,arg(tc,1));socketReturn(desc,tc,r<0?-errno:r);return true;}
    if (name == "listen") { int r = ::listen(host, arg(tc, 1)); socketReturn(desc, tc, r < 0 ? -errno : r); return true; }
    if (name == "bind" || name == "connect") {
        sockaddr_un address{};
        const size_t length = arg(tc, 2);
        if (length <= offsetof(sockaddr_un, sun_path) || length > sizeof(address) ||
            !proxy.tryReadBlob(arg(tc, 1), &address, length)) { socketReturn(desc, tc, -EINVAL); return true; }
        if (address.sun_family != AF_UNIX) { socketReturn(desc, tc, -EAFNOSUPPORT); return true; }
        // Only pathname UNIX sockets. No abstract namespace or SCM_RIGHTS.
        const size_t available = length - offsetof(sockaddr_un, sun_path);
        if (!address.sun_path[0] || strnlen(address.sun_path, available) == available) { socketReturn(desc, tc, -EINVAL); return true; }
        const std::string guest = address.sun_path;
        const std::string path = p->checkPathRedirect(p->absolutePath(guest, true));
        if (path.size() >= sizeof(address.sun_path)) { socketReturn(desc, tc, -ENAMETOOLONG); return true; }
        std::strcpy(address.sun_path, path.c_str());
        std::cout << "[P3-UNIX-PATH] guest=" << guest << " host=" << path << '\n';
        int r = name == "bind" ? ::bind(host, reinterpret_cast<sockaddr*>(&address), sizeof(address)) :
                                 ::connect(host, reinterpret_cast<sockaddr*>(&address), sizeof(address));
        if (r < 0 && name == "connect" && (errno == EINPROGRESS || errno == EAGAIN) && !(entry->getFlags() & O_NONBLOCK)) {
            const bool retryConnection = errno == EAGAIN;
            socketWait(desc, tc, host, POLLOUT, socketStates()[entry].sendTimeout, [entry, host, address, retryConnection]() -> int64_t {
                if (retryConnection) {
                    int r = ::connect(host, reinterpret_cast<const sockaddr*>(&address), sizeof(address));
                    return r < 0 && errno != EISCONN ? -errno : 0;
                }
                int error = 0; socklen_t n = sizeof(error);
                if (::getsockopt(host, SOL_SOCKET, SO_ERROR, &error, &n)) return -errno;
                return error ? -error : 0;
            });
        } else socketReturn(desc, tc, r < 0 ? -errno : r);
        return true;
    }
    if (name == "setsockopt") {
        const int level = arg(tc, 1), option = arg(tc, 2);
        const Addr address = arg(tc, 3); const size_t length = arg(tc, 4);
        if (level == 6 && option == 1) {socketReturn(desc,tc,-EOPNOTSUPP);return true;}
        if (level != SOL_SOCKET) { socketReturn(desc, tc, -ENOPROTOOPT); return true; }
        if (option == SO_RCVTIMEO || option == SO_SNDTIMEO) {
            int64_t value[2];
            if (length != sizeof(value) || !proxy.tryReadBlob(address, value, sizeof(value))) { socketReturn(desc, tc, -EINVAL); return true; }
            if (value[0] < 0 || value[1] < 0 || value[1] >= 1000000 || value[0] > 1000000) { socketReturn(desc, tc, -EINVAL); return true; }
            Tick timeout = value[0] * 1000000000000ULL + value[1] * 1000000ULL;
            if (option == SO_RCVTIMEO) socketStates()[entry].receiveTimeout = timeout;
            else socketStates()[entry].sendTimeout = timeout;
            socketReturn(desc, tc, 0); return true;
        }
        if (option != SO_REUSEADDR && option != SO_KEEPALIVE) { socketReturn(desc, tc, -ENOPROTOOPT); return true; }
        int value;
        if (length != sizeof(value) || !proxy.tryReadBlob(address, &value, sizeof(value))) { socketReturn(desc, tc, -EINVAL); return true; }
        int r = ::setsockopt(host, level, option, &value, sizeof(value));
        socketReturn(desc, tc, r < 0 ? -errno : r); return true;
    }
    auto copyAddress = [tc](Addr address, Addr lenptr, sockaddr_un &value, socklen_t length) -> bool {
        if (!address) return true;
        socklen_t capacity;
        auto proxy = SETranslatingPortProxy(tc);
        if (!lenptr || !proxy.tryReadBlob(lenptr, &capacity, sizeof(capacity))) return false;
        if (!proxy.tryWriteBlob(address, &value, std::min(capacity, length))) return false;
        return proxy.tryWriteBlob(lenptr, &length, sizeof(length));
    };
    if (name == "getsockname") {
        sockaddr_un value{}; socklen_t length = sizeof(value);
        int r = ::getsockname(host, reinterpret_cast<sockaddr*>(&value), &length);
        // Convert backing path back to the original guest namespace.
        if (!r && value.sun_path[0]) {
            std::string guest = value.sun_path;
            // Remembering guest paths is preferable to guessing rootfs prefixes.
            const char *root = std::getenv("P3_GUEST_ROOT");
            if (root && guest.rfind(root, 0) == 0) guest = guest.substr(std::strlen(root));
            std::strncpy(value.sun_path, guest.c_str(), sizeof(value.sun_path)-1);
            length = offsetof(sockaddr_un, sun_path) + guest.size() + 1;
        }
        socketReturn(desc, tc, r < 0 ? -errno : copyAddress(arg(tc, 1), arg(tc, 2), value, length) ? 0 : -EFAULT);
        return true;
    }
    if (name == "accept" || name == "accept4") {
        const Addr address = arg(tc, 1), lenptr = arg(tc, 2);
        const int flags = name == "accept4" ? arg(tc, 3) : 0;
        if (flags & ~(SOCK_NONBLOCK | SOCK_CLOEXEC)) { socketReturn(desc, tc, -EINVAL); return true; }
        auto execute = [tc, p, host, entry, address, lenptr, flags, copyAddress]() -> int64_t {
            sockaddr_un value{}; socklen_t length = sizeof(value);
            int accepted = ::accept4(host, reinterpret_cast<sockaddr*>(&value), &length, SOCK_NONBLOCK | SOCK_CLOEXEC);
            if (accepted < 0) return -errno;
            if (!copyAddress(address, lenptr, value, length)) { ::close(accepted); return -EFAULT; }
            auto child = std::make_shared<SocketFDEntry>(accepted, AF_UNIX, SOCK_STREAM, 0, flags & SOCK_CLOEXEC);
            child->setFlags(flags & SOCK_NONBLOCK ? O_NONBLOCK : 0);
            socketStates()[child] = {};
            socketStates()[child].identity = static_cast<uint64_t>(accepted)+1;
            return p->fds->allocFD(child);
        };
        auto r = execute();
        if (r == -EAGAIN && !(entry->getFlags() & O_NONBLOCK)) socketWait(desc, tc, host, POLLIN, socketStates()[entry].receiveTimeout, execute);
        else socketReturn(desc, tc, r);
        return true;
    }
    const bool input = name == "read" || name == "recvfrom";
    const Addr address = arg(tc, 1); const uint64_t size = arg(tc, 2);
    int flags = (name == "sendto" || name == "recvfrom") ? arg(tc, 3) : 0;
    if (size > (16ULL << 20) || (flags & ~(MSG_DONTWAIT | MSG_NOSIGNAL | MSG_PEEK))) { socketReturn(desc, tc, -EINVAL); return true; }
    if ((name == "sendto" || name == "recvfrom") && arg(tc, 4)) { socketReturn(desc, tc, -ENOSYS); return true; }
    auto buffer = std::make_shared<std::vector<uint8_t>>(size);
    if (!input && size && !proxy.tryReadBlob(address, buffer->data(), size)) { socketReturn(desc, tc, -EFAULT); return true; }
    auto execute = [tc, entry, host, input, address, size, flags, buffer]() -> int64_t {
        ssize_t r = input ? ::recv(host, buffer->data(), size, flags | MSG_DONTWAIT) :
                            ::send(host, buffer->data(), size, flags | MSG_DONTWAIT | MSG_NOSIGNAL);
        if (r < 0) return -errno;
        if (input && r && !SETranslatingPortProxy(tc).tryWriteBlob(address, buffer->data(), r)) return -EFAULT;
        return r;
    };
    auto r = execute();
    if (r == -EAGAIN && !(flags & MSG_DONTWAIT) && !(entry->getFlags() & O_NONBLOCK))
        socketWait(desc, tc, host, input ? POLLIN : POLLOUT,
                   input ? socketStates()[entry].receiveTimeout : socketStates()[entry].sendTimeout, execute);
    else socketReturn(desc, tc, r);
    return true;
}
} // namespace gem5::phase3
#endif
