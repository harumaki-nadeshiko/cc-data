#include "protocol/CoherenceMessage.hh"

#include <cstddef>
#include <cstdint>

using namespace cc::glob;

static_assert(static_cast<uint16_t>(CoherenceMessageType::PeerExit) == 30);
static_assert(static_cast<uint16_t>(CoherenceMessageType::HAPermissionReq) == 31);
static_assert(static_cast<uint16_t>(CoherenceMessageType::HAPermissionResp) == 32);
static_assert(static_cast<uint16_t>(CoherenceMessageType::HAPermissionAck) == 33);
static_assert(static_cast<uint16_t>(CoherenceMessageType::HAPresenceProbeReq) == 34);
static_assert(static_cast<uint16_t>(CoherenceMessageType::HAPresenceProbeResp) == 35);
static_assert(static_cast<uint16_t>(CoherenceMessageType::NetworkExit) == 36);
static_assert(static_cast<uint16_t>(CoherenceMessageType::AtomicReq) == 37);
static_assert(static_cast<uint16_t>(CoherenceMessageType::ReservationReleaseResp) == 41);
static_assert(static_cast<uint16_t>(CoherenceMessageType::OuterFenceReq) == 42);
static_assert(static_cast<uint16_t>(CoherenceMessageType::OuterFenceResp) == 43);
static_assert(CFLAG_PEER_EXIT_ACK == (1u << 8));
static_assert(CFLAG_ORDER_INJECT == (1u << 13));
static_assert(alignof(CoherenceMessageHeader) == 8);
static_assert(offsetof(CoherenceMessageHeader, type) == 0);
static_assert(offsetof(CoherenceMessageHeader, flags) == 20);
static_assert(offsetof(CoherenceMessageHeader, homeLinePa) == 24);
static_assert(offsetof(CoherenceMessageHeader, localLinePa) == 32);
static_assert(offsetof(CoherenceMessageHeader, epoch) == 40);
static_assert(offsetof(CoherenceMessageHeader, reqId) == 48);
static_assert(offsetof(CoherenceMessageHeader, seqNum) == 56);
static_assert(offsetof(CoherenceMessageHeader, enqueueTick) == 64);
static_assert(offsetof(CoherenceMessageHeader, readyTick) == 72);
static_assert(offsetof(CoherenceMessageHeader, order) == 80);
static_assert(sizeof(CoherenceMessageHeader) == 120);
static_assert(sizeof(cc::order::Stream) == 24);
static_assert(sizeof(cc::order::Stamp) == 40);
static_assert(sizeof(cc::order::Fence) == 48);
static_assert(sizeof(UBOuterFenceReqBody) == 72);
static_assert(offsetof(UBOuterFenceReqBody, retireThrough) == 48);
static_assert(offsetof(UBOuterFenceReqBody, acceptedCount) == 56);
static_assert(offsetof(UBOuterFenceReqBody, version) == 64);
static_assert(sizeof(UBOuterFenceRespBody) == 64);
static_assert(offsetof(UBOuterFenceRespBody, completedCount) == 48);
static_assert(offsetof(UBOuterFenceRespBody, accepted) == 57);

static_assert(sizeof(UBWritebackKind) == 1);
static_assert(sizeof(UBWriteDisposition) == 1);
static_assert(offsetof(UBWritebackReqBody, kind) == 0);
static_assert(offsetof(UBWritebackReqBody, disposition) == 1);
static_assert(offsetof(UBWritebackReqBody, hasData) == 2);
static_assert(offsetof(UBWritebackReqBody, reserved) == 3);
static_assert(offsetof(UBWritebackReqBody, byteMask) == 8);
static_assert(offsetof(UBWritebackReqBody, data) == 16);
static_assert(sizeof(UBWritebackReqBody) == 128);
static_assert(offsetof(UBWritebackReqBody, parentInvalidateReqId) == 80);
static_assert(offsetof(UBWritebackReqBody, parentInvalidateEpoch) == 88);
static_assert(static_cast<uint8_t>(UBWritebackKind::InternalPublication) == 2);

static_assert(offsetof(UBHAPermissionReqBody, operation) == 0);
static_assert(offsetof(UBHAPermissionReqBody, reserved) == 1);
static_assert(offsetof(UBHAPermissionReqBody, permissionEpoch) == 8);
static_assert(offsetof(UBHAPermissionReqBody, byteMask) == 16);
static_assert(offsetof(UBHAPermissionReqBody, data) == 24);
static_assert(sizeof(UBHAPermissionReqBody) == 88);
static_assert(offsetof(UBHAPermissionRespBody, operation) == 0);
static_assert(offsetof(UBHAPermissionRespBody, status) == 1);
static_assert(offsetof(UBHAPermissionRespBody, hasData) == 2);
static_assert(offsetof(UBHAPermissionRespBody, permissionEpoch) == 8);
static_assert(offsetof(UBHAPermissionRespBody, data) == 16);
static_assert(sizeof(UBHAPermissionRespBody) == 80);
static_assert(sizeof(UBHAPermissionAckBody) == 16);
static_assert(offsetof(UBHAPermissionAckBody, permissionEpoch) == 8);
static_assert(sizeof(UBHAPresenceProbeReqBody) == 16);
static_assert(sizeof(UBHAPresenceProbeRespBody) == 16);
static_assert(offsetof(UBHAPresenceProbeRespBody, observedEpoch) == 8);
static_assert(sizeof(UBReadReqBody) == 64);
static_assert(sizeof(UBReadRespBody) == 136);
static_assert(offsetof(UBReadRespBody, grantData) == 64);
static_assert(sizeof(UBRecallRespBody) == 104);
static_assert(sizeof(AtomicChildContext) == 40);
static_assert(sizeof(UBAtomicReqBody) == 72 && sizeof(UBAtomicRespBody) == 72);
static_assert(sizeof(UBAtomicAckBody) == 16);
static_assert(sizeof(UBWritebackRespBody) == 1);
static_assert(alignof(CoherenceMessageBody) == 8);
static_assert(sizeof(CoherenceMessageBody) == 264);
static_assert(offsetof(CoherenceMessage, h) == 0);
static_assert(offsetof(CoherenceMessage, b) == 120);
static_assert(alignof(CoherenceMessage) == 8);
static_assert(sizeof(CoherenceMessage) == 384);

int main()
{
    UBWritebackReqBody body;
    CoherenceMessage message;
    message.h.type = CoherenceMessageType::OuterFenceReq;
    message.h.order.stream = {123, 4, 5, 6};
    message.h.order.seq = 17;
    message.b.outerFenceReq = UBOuterFenceReqBody{};
    message.b.outerFenceReq.fence.stream = message.h.order.stream;
    message.b.outerFenceReq.fence.id = 8;
    message.b.outerFenceReq.fence.cut = 17;
    message.b.outerFenceReq.acceptedCount = 3;
    CoherenceMessage copy;
    std::memcpy(&copy, &message, sizeof(copy));
    return body.byteMask == 0 && copy.h.order.seq == 17 &&
        copy.b.outerFenceReq.fence.stream == message.h.order.stream &&
        copy.b.outerFenceReq.acceptedCount == 3 ? 0 : 1;
}
