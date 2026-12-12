#ifndef UBCC_UPGRADE_WIRE_HH
#define UBCC_UPGRADE_WIRE_HH
#include "UBCCController.hh"

// Shared by the actual wire dispatcher and its linked controller tests. Order
// admission is deliberately before replay and every protocol side effect.
inline bool handleOuterUpgradeWire(cc::glob::UBCCController &ubcc, int nid, int sid,
    const cc::glob::CoherenceMessage &msg, cc::glob::CoherenceMessage &response,
    bool &hasResponse)
{
    using namespace cc::glob;
    hasResponse = false;
    if (!ubcc.acceptOuterOrder(msg)) return true;
    if (msg.b.upgradeReq.parentReadReqId) {
        if (msg.b.upgradeReq.recoveryVersion!=cc::ru::WireVersion ||
            !ubcc.splitUpgradeParentKnown(msg)) {
            response.h=msg.h; response.h.type=CoherenceMessageType::UpgradeResp;
            response.h.srcNode=nid;response.h.srcSocket=sid;
            response.h.dstNode=msg.h.srcNode;response.h.dstSocket=msg.h.srcSocket;
            response.h.flags=CFLAG_DEFERRED;hasResponse=true;
            return true; // RECOVERY_BLOCKED; no unknown parent may commit
        }
    }
    if (ubcc.replayOuterUpgradeReject(msg, response)) {
        hasResponse = true;
        return true;
    }
    bool notSharer = false, deferred = false;
    const bool accepted = ubcc.processOuterUpgradeReq(msg.h.homeLinePa,
        msg.h.requesterNode, msg.h.epoch, msg.h.reqId, msg.b.upgradeReq.desiredPerm,
        static_cast<UBCC_UpgradeCause>(msg.b.upgradeReq.cause), &notSharer,
        &deferred, msg.h.srcSocket, &msg);
    response.h = msg.h;
    response.h.type = CoherenceMessageType::UpgradeResp;
    response.h.srcNode = nid; response.h.srcSocket = sid;
    response.h.dstNode = msg.h.srcNode; response.h.dstSocket = msg.h.srcSocket;
    const bool recovery=msg.b.upgradeReq.recoveryVersion==cc::ru::WireVersion &&
                        msg.b.upgradeReq.parentReadReqId;
    if (recovery && !accepted && !notSharer) deferred=true;
    response.h.flags = deferred ? CFLAG_DEFERRED : accepted ? CFLAG_ACCEPTED :
        notSharer ? CFLAG_BUSY : 0;
    response.b.upgradeResp.upgradeTargetMask = accepted ?
        ubcc.getUpgradePendingTargetMask(msg.h.homeLinePa) : 0;
    response.b.upgradeResp.committedEpoch = ubcc.getEpochForLine(msg.h.homeLinePa);
    response.b.upgradeResp.grantEpoch = accepted ? ubcc.upgradeGrantEpoch(msg.h.homeLinePa) : 0;
    if (!accepted && !deferred) ubcc.finishOuterUpgradeReject(msg, response);
    hasResponse = true;
    return true;
}
#endif
