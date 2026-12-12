#include "platform.h"
#include "cxlalloc.h"
#include <fcntl.h>
#include <sys/mman.h>
#include <unistd.h>
#include <mutex>
#include <memory>

namespace tigon_dsm {
namespace {
std::unique_ptr<dsm::space> mapping;
std::unique_ptr<dsm::allocator> heap;
unsigned local_node = 0;
unsigned local_nodes = 0;
unsigned local_sockets = 1;
std::mutex attach_lock;
struct alignas(64) Root {
    alignas(64) uint64_t ready = 0;
    alignas(64) uint64_t roots[16]{};
};
Root &root() { return mapping->at<Root>(dsm::ptr::make(0, 0, 64)); }
dsm::ptr plane_ptr(uint64_t ordinal) {
    const unsigned plane = ordinal / dsm::compat_size;
    if (plane >= local_nodes * local_sockets)
        throw std::out_of_range("packed DSM plane exceeds topology");
    return dsm::ptr::make(plane / local_sockets, plane % local_sockets,
                          ordinal % dsm::compat_size);
}
unsigned configured_sockets() {
    const char *value = getenv("TIGON_DSM_SOCKETS");
    if (!value || !*value) return 1;
    char *end = nullptr;
    const unsigned long parsed = strtoul(value, &end, 10);
    if (!end || *end || parsed < 1 || parsed > 32)
        throw std::invalid_argument("TIGON_DSM_SOCKETS must be in [1,32]");
    return static_cast<unsigned>(parsed);
}
}
const dsm::space &space() {
    if (!mapping) throw std::logic_error("DSM not attached");
    return *mapping;
}
unsigned node_id() { return local_node; }
void attach(unsigned node, unsigned nodes, bool simulated) {
    std::lock_guard<std::mutex> guard(attach_lock);
    const unsigned sockets = configured_sockets();
    if (!nodes || nodes > 16 || sockets > 32 || nodes * sockets > 32 || node >= nodes)
        throw std::invalid_argument("DSM topology must be nodes<=16, sockets<=32, planes<=32");
    const uint64_t planes = uint64_t(nodes) * sockets;
    if (mapping) {
        if (local_node != node || local_nodes != nodes || local_sockets != sockets ||
            mapping->segments().size() != planes)
            throw std::logic_error("inconsistent DSM attachment");
        return;
    }
    local_node = node;
    local_nodes = nodes;
    local_sockets = sockets;
    std::vector<dsm::segment> segments;
    if (simulated) {
        for (unsigned h = 0; h < nodes; ++h)
            for (unsigned s = 0; s < sockets; ++s)
                segments.push_back(dsm::platform::se_segment(h, s, nodes, sockets));
    } else {
        const char *path = getenv("TIGON_DSM_FILE");
        if (!path) throw std::invalid_argument("TIGON_DSM_FILE required for native reference");
        int fd = open(path, O_RDWR | O_CREAT, 0600);
        if (fd < 0 || ftruncate(fd, planes * dsm::compat_size))
            throw std::runtime_error("DSM backing file");
        // Independent process VAs intentionally exercise offset relocation.
        void *base = mmap(nullptr, planes * dsm::compat_size, PROT_READ | PROT_WRITE,
                          MAP_SHARED, fd, 0);
        close(fd);
        if (base == MAP_FAILED) throw std::runtime_error("DSM mmap");
        for (unsigned h = 0; h < nodes; ++h)
            for (unsigned s = 0; s < sockets; ++s)
                segments.push_back({h, s, dsm::compat_size,
                    reinterpret_cast<uintptr_t>(base) + (uint64_t(h) * sockets + s) * dsm::compat_size});
    }
    mapping.reset(new dsm::space(std::move(segments)));
    heap.reset(new dsm::allocator(*mapping, 65536));
    if (node == 0) {
        dsm::platform::initialize(&root());
        heap->initialize();
        dsm::platform::store(&root().ready, 0x50365449474f4eULL);
    } else {
        while (dsm::platform::load(&root().ready) != 0x50365449474f4eULL)
            relax();
    }
}
uint64_t encode(const void *p) {
    if (!p) return 0;
    auto va = reinterpret_cast<uintptr_t>(p);
    for (const auto &s : space().segments())
        if (va >= s.base && va - s.base < s.length)
            return (uint64_t(s.home) * local_sockets + s.socket) * dsm::compat_size
                   + va - s.base + 1;
    throw std::out_of_range("pointer outside DSM");
}
void *decode(uint64_t offset) {
    if (!offset) return nullptr;
    --offset;
    return space().resolve(plane_ptr(offset), 1);
}
bool valid_offset(uint64_t offset) {
    return offset && offset <= space().segments().size() * dsm::compat_size;
}
} // namespace tigon_dsm

extern "C" {
void cxlalloc_init_backend(const char *) {}
void cxlalloc_set_log(const char *) {}
void cxlalloc_init(const char *, size_t, uint8_t, uint8_t, uint8_t id, uint8_t nodes) {
    tigon_dsm::attach(id, nodes, getenv("TIGON_DSM_SIM") != nullptr);
}
void cxlalloc_init_thread(size_t) {}
void *cxlalloc_malloc(size_t n) {
    auto p = tigon_dsm::heap->alloc(n, tigon_dsm::node_id());
    if (!p) throw std::bad_alloc();
    return tigon_dsm::space().resolve(p, n);
}
void cxlalloc_free(void *p) {
    if (!p) return;
    tigon_dsm::heap->free(tigon_dsm::plane_ptr(tigon_dsm::encode(p) - 1));
}
bool cxlalloc_pointer_to_offset(const void *p, uint64_t *offset) {
    try { *offset = tigon_dsm::encode(p); return true; }
    catch (const std::out_of_range &) { return false; }
}
void *cxlalloc_offset_to_pointer(uint64_t offset) { return tigon_dsm::decode(offset); }
void *cxlalloc_get_root(size_t i) {
    if (i >= 16) throw std::out_of_range("DSM root");
    return tigon_dsm::decode(dsm::platform::load(&tigon_dsm::root().roots[i]));
}
void cxlalloc_set_root(size_t i, void *p) {
    if (i >= 16) throw std::out_of_range("DSM root");
    dsm::platform::store(&tigon_dsm::root().roots[i], tigon_dsm::encode(p));
}
void cxlalloc_close() {}
}
