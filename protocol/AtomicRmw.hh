#ifndef CC_EP_ATOMIC_RMW_HH
#define CC_EP_ATOMIC_RMW_HH
#include "CoherenceMessage.hh"
namespace cc { namespace glob {
inline AtomicStatus validateAtomicDesc(const UBAtomicReqBody &d, uint64_t line)
{
    if (d.version != 2 || static_cast<unsigned>(d.op) > 4)
        return AtomicStatus::Unsupported;
    if (d.size != 4 && d.size != 8) return AtomicStatus::Unsupported;
    if ((line & 63) || d.offset % d.size || d.offset + d.size > 64 ||
        static_cast<unsigned>(d.order) > 4 ||
        static_cast<unsigned>(d.failureOrder) > 4 ||
        d.failureOrder == AtomicOrder::Release ||
        d.failureOrder == AtomicOrder::AcqRel || d.options)
        return AtomicStatus::InvalidArgument;
    return AtomicStatus::Completed;
}
inline uint64_t decodeLE(const uint8_t *p, unsigned size)
{
    uint64_t v = 0;
    for (unsigned i = 0; i < size; ++i) v |= uint64_t(p[i]) << (8 * i);
    return v;
}
inline void encodeLE(uint8_t *p, unsigned size, uint64_t value)
{
    for (unsigned i = 0; i < size; ++i) p[i] = uint8_t(value >> (8 * i));
}
inline UBAtomicRespBody evaluateAtomic(const UBAtomicReqBody &d,
                                       uint8_t *line, bool validClaim = false)
{
    UBAtomicRespBody r;
    r.op = d.op; r.size = d.size; r.sessionId = d.sessionId;
    r.status = validateAtomicDesc(d, 0);
    if (r.status != AtomicStatus::Completed) return r;
    const uint64_t mask = d.size == 4 ? 0xffffffffULL : ~0ULL;
    r.oldValue = decodeLE(line + d.offset, d.size);
    uint64_t next = d.operand & mask;
    switch (d.op) {
      case AtomicOp::CompareExchange:
        r.success = r.oldValue == (d.compare & mask);
        r.didWrite = r.success;
        break;
      case AtomicOp::FetchAdd:
        next = (r.oldValue + d.operand) & mask;
        r.success = r.didWrite = 1;
        break;
      case AtomicOp::Exchange: r.success = r.didWrite = 1; break;
      case AtomicOp::ReserveRead: r.success = 1; break;
      case AtomicOp::StoreConditional:
        r.success = r.didWrite = validClaim; break;
    }
    if (r.didWrite) encodeLE(line + d.offset, d.size, next);
    return r;
}
} }
#endif
