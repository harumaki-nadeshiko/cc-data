#ifndef CC_TEST_ONLY_ORDER_FAULTS_HH
#define CC_TEST_ONLY_ORDER_FAULTS_HH

#include "protocol/CoherenceMessage.hh"
#include "protocol/TestOnlyOrderDelivery.hh"

namespace cc { namespace testonly {
constexpr uint64_t OldTombstoneTicks = 10000000;
constexpr uint64_t LateClearTicks = 20000001;
inline bool queueAckStamp(const cc::order::Stamp &stamp) {
    const auto argument = cc::order::injectionEpoch(stamp) >> 32;
    return (argument & 0x100) && ((argument >> 4) & 3) == 2;
}
// HA's TEST-ONLY Clear is a receipt for an actually acknowledged install.
// It neither grants permission nor reapplies data. The same exact descriptor
// is constructed at the requester and Home after the real InstallAck.
inline bool haClearStamp(const cc::order::Stamp &stamp) {
    return enabled() && stamp.seq &&
        ((cc::order::injectionEpoch(stamp) >> 32) == 3 || queueAckStamp(stamp));
}
inline cc::glob::CoherenceMessage haClearRequest(const cc::glob::CoherenceMessage &ack) {
    auto request = ack;
    request.h.type = cc::glob::CoherenceMessageType::ClearReq;
    request.h.flags = 0;
    request.h.homeNode = ack.h.dstNode;
    request.h.homeSocket = ack.h.dstSocket;
    request.h.requesterNode = ack.h.srcNode;
    request.h.epoch = ack.b.haPermissionAck.permissionEpoch;
    request.b.clearReq = cc::glob::UBClearReqBody{};
    return request;
}
inline bool completeQueueClearIdentity(const cc::glob::CoherenceMessage &request) {
    return request.h.type == cc::glob::CoherenceMessageType::ClearReq &&
        request.h.reqId && request.h.order.stream.session &&
        request.h.order.stream.generation && request.h.order.seq &&
        queueAckStamp(request.h.order);
}
inline bool sameClearRequest(const cc::glob::CoherenceMessage &a,
                             const cc::glob::CoherenceMessage &b) {
    return a.h.type == cc::glob::CoherenceMessageType::ClearReq && a.h.type == b.h.type &&
        a.h.reqId == b.h.reqId && a.h.epoch == b.h.epoch && a.h.homeLinePa == b.h.homeLinePa &&
        a.h.srcNode == b.h.srcNode && a.h.srcSocket == b.h.srcSocket &&
        a.h.dstNode == b.h.dstNode && a.h.dstSocket == b.h.dstSocket &&
        a.h.homeNode == b.h.homeNode && a.h.homeSocket == b.h.homeSocket &&
        a.h.requesterNode == b.h.requesterNode && a.b.clearReq.reason == b.b.clearReq.reason &&
        cc::order::sameStamp(a.h.order, b.h.order) &&
        cc::order::injectionEpoch(a.h.order) == cc::order::injectionEpoch(b.h.order);
}
inline bool clearResponseMatches(const cc::glob::CoherenceMessage &request,
                                 const cc::glob::CoherenceMessage &response) {
    const auto &q = request.h;
    const auto &r = response.h;
    return q.type == cc::glob::CoherenceMessageType::ClearReq &&
        r.type == cc::glob::CoherenceMessageType::ClearResp &&
        q.reqId == r.reqId && q.epoch == r.epoch && q.homeLinePa == r.homeLinePa &&
        q.dstNode == r.srcNode && q.dstSocket == r.srcSocket &&
        q.srcNode == r.dstNode && q.srcSocket == r.dstSocket &&
        q.homeNode == r.homeNode && q.homeSocket == r.homeSocket &&
        cc::order::sameStamp(q.order, r.order) &&
        cc::order::injectionEpoch(q.order) == cc::order::injectionEpoch(r.order);
}
} }
#endif
