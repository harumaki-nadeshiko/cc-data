#include "modules/hamodule/HAController.hh"

#include <cstdlib>
#include <stdexcept>
#include <iostream>

namespace cc::ha {

namespace {
unsigned popcount(std::uint64_t value)
{
    unsigned n = 0;
    while (value) { value &= value - 1; ++n; }
    return n;
}
unsigned firstSet(std::uint64_t value)
{
    unsigned n = 0;
    while (!(value & 1)) { value >>= 1; ++n; }
    return n;
}

bool ablatePersistBeforeWriteGrant()
{
    const char *value = std::getenv("HA_ABLATE_PERSIST_BEFORE_GRANT");
    return value && value[0] != '\0' && value[0] != '0';
}
}

HAController::Payload HAController::Payload::fromU64(std::uint64_t value)
{
    Payload result;
    result.valid = true;
    for (unsigned i = 0; i < 8; ++i)
        result.bytes[i] = static_cast<std::uint8_t>(value >> (i * 8));
    return result;
}

HAController::HAController(const Config &config)
    : directory_(config.directory), queueDepth_(config.perAddressQueueDepth),
      unavailable_(static_cast<std::size_t>(directory_.lineCount()), 0)
{
    if (!queueDepth_)
        throw std::invalid_argument("HAController queue depth must be non-zero");
}

void HAController::validateAddressNode(std::uint64_t address, std::uint32_t node) const
{
    if (address % directory_.config().lineBytes)
        throw std::out_of_range("HAController address is not line aligned");
    if (node >= directory_.config().nodeCount)
        throw std::out_of_range("HAController node is outside configured range");
}

bool HAController::unavailable(std::uint64_t address) const noexcept
{
    return directory_.contains(address) &&
        unavailable_[static_cast<std::size_t>((address - directory_.config().base) /
                                              directory_.config().lineBytes)];
}

bool HAController::submit(const Request &request)
{
    if(request.kind!=RequestKind::Atomic) validateAddressNode(request.address, request.requester);
    if (!request.requestId)
        throw std::invalid_argument("HAController requestId zero is reserved");
    if (request.kind == RequestKind::Write &&
        (!request.data.valid || !request.byteMask))
        throw std::invalid_argument("HAController write requires data and a non-zero mask");
    if (request.kind == RequestKind::Read && request.byteMask)
        throw std::invalid_argument("HAController read mask must be zero");
    const auto &orderWire = request.kind == RequestKind::Atomic
        ? request.atomicWire : request.orderWire;
    if (!homeOrder_.accept(orderWire, atomicTick_)) {
        actions_.push_back({request.kind == RequestKind::Atomic ? ActionKind::AtomicResult : ActionKind::Reject,
                            request.address, request.requester,
                            request.requester, request.requestId, {}});
        if (request.kind == RequestKind::Atomic) {
            actions_.back().atomicResult.status = cc::glob::AtomicStatus::RetryableBusy;
            actions_.back().atomicResult.sessionId = request.atomicWire.b.atomicReq.sessionId;
            actions_.back().atomicResult.op = request.atomicWire.b.atomicReq.op;
            actions_.back().atomicResult.size = request.atomicWire.b.atomicReq.size;
        }
        return false;
    }
    if(request.kind==RequestKind::Atomic) {
        using namespace cc::glob;
        const auto &m=request.atomicWire;
        atomicReplay_.retire(atomicKey(m).stream,m.b.atomicReq.retireThrough);
        UBAtomicRespBody r;
        r.op=m.b.atomicReq.op; r.size=m.b.atomicReq.size; r.sessionId=m.b.atomicReq.sessionId;
        auto status=atomicReplay_.lookup(m,&r);
        auto rejectAtomic=[&](AtomicStatus s) {
            r.status=s;
            actions_.push_back({ActionKind::AtomicResult,request.address,request.requester,
                                request.requester,request.requestId,{}});
            actions_.back().atomicResult=r;
            std::cout << "[ATOMIC-STATUS] home=" << m.h.homeNode << ':' << m.h.homeSocket
                << " session=" << r.sessionId << " node=" << m.h.srcNode << " socket=" << m.h.srcSocket
                << " reqId=" << m.h.reqId << " status=" << unsigned(s) << std::endl;
        };
        if(status!=AtomicStatus::RetryableBusy) {
            if(status==AtomicStatus::Completed && r.status==AtomicStatus::Completed) {
                ++replays_;
                Transaction replay; replay.request=request; replay.atomicResult=r;
                replay.phase=Phase::AtomicCommit;
                uint64_t value=r.oldValue;
                if(r.didWrite) value=m.b.atomicReq.op==AtomicOp::FetchAdd ? value+m.b.atomicReq.operand:m.b.atomicReq.operand;
                if(m.b.atomicReq.offset+m.b.atomicReq.size<=64)
                    encodeLE(replay.data.bytes.data()+m.b.atomicReq.offset,m.b.atomicReq.size,value);
                atomicEvent("REPLAY",replay);
            }
            rejectAtomic(status==AtomicStatus::Completed ? r.status : status); return true;
        }
        const bool continuation=atomicLiveness_.continuation(m);
        const auto *turn=atomicLiveness_.turn(request.address);
        const auto ll=turn ? turn->parent.key:AtomicKey{};
        if((queued(request.address)>=queueDepth_ && !continuation) ||
           writebacks_.count(request.address) || !atomicReplay_.reserve(m,continuation ? &ll:nullptr)) {
            rejectAtomic(AtomicStatus::RetryableBusy); return false;
        }
        status=validateAtomicDesc(m.b.atomicReq,m.h.homeLinePa);
        if(status!=AtomicStatus::Completed) {
            r.status=status; atomicReplay_.commit(m,r); homeOrder_.atomicCommitted(m);
            rejectAtomic(status); return true;
        }
        if(m.b.atomicReq.op==AtomicOp::ReserveRead &&
           (!atomicReservations_.acquire(atomicKey(m)) || !atomicReplay_.reserveContinuation(m))) {
            atomicReservations_.releaseCredit(atomicKey(m)); atomicReplay_.unreserve(m);
            rejectAtomic(AtomicStatus::RetryableBusy); return false;
        }
        if(!continuation && !atomicLiveness_.admit(request.address,atomicKey(m),m.b.atomicReq.monitor,
            true,m.b.atomicReq.op==AtomicOp::ReserveRead,atomicTick_)) {
            atomicReservations_.releaseCredit(atomicKey(m)); atomicReplay_.releaseContinuation(atomicKey(m));
            atomicReplay_.unreserve(m); rejectAtomic(AtomicStatus::RetryableBusy); return false;
        }
        const auto *parent=continuation ? &turn->parent : atomicLiveness_.find(request.address,atomicKey(m));
        std::cout << "[ATOMIC-ADMIT] node=" << m.h.srcNode << " socket=" << m.h.srcSocket
            << " seq_cpu=" << m.b.atomicReq.monitor.cpu << " context=" << m.b.atomicReq.monitor.context
            << " generation=" << m.b.atomicReq.monitor.generation << " line=" << request.address
            << " session=" << m.b.atomicReq.sessionId << " ll_req_id=" << (continuation ? ll.reqId:m.h.reqId)
            << " token=" << m.b.atomicReq.reservationId << " token_epoch=" << m.b.atomicReq.reservationEpoch
            << " turn_generation=" << (turn ? turn->generation:0) << " continuation=" << continuation
            << " credit_acquired=1 ticket=" << (parent ? parent->ticket:0)
            << " queue_depth=" << atomicLiveness_.lines.at(request.address).queue.size()
            << " turn_present=" << bool(turn) << std::endl;
    }
    // Do not install a new holder while an earlier release can still commit.
    // The adapter retains the wire context and returns RetryableBusy for Reject.
    if (writebacks_.find(request.address) != writebacks_.end()) {
        actions_.push_back({ActionKind::Reject, request.address, request.requester,
                            request.requester, request.requestId, {}});
        return false;
    }
    if (unavailable(request.address)) {
        actions_.push_back({ActionKind::Reject, request.address, request.requester,
                            request.requester, request.requestId, {}});
        actions_.back().permanentReject = true;
        return false;
    }
    if(request.kind!=RequestKind::Atomic && (queued(request.address)>=queueDepth_ ||
       !atomicLiveness_.admit(request.address,fairKey(request),{},false,false,atomicTick_,1))) {
        actions_.push_back({ActionKind::Reject,request.address,request.requester,request.requester,request.requestId,{}});
        return false;
    }
    LineWork &work = work_[request.address];
    work.waiting.push_back(request);
    select(request.address);
    return true;
}

bool HAController::submitOverflow(const Request &request)
{
    validateAddressNode(request.address, request.requester);
    if (directory_.contains(request.address)) return submit(request);
    if (!request.requestId)
        throw std::invalid_argument("HAController requestId zero is reserved");
    if (request.kind == RequestKind::Write &&
        (!request.data.valid || !request.byteMask))
        throw std::invalid_argument("HAController write requires data and a non-zero mask");
    if (request.kind == RequestKind::Read && request.byteMask)
        throw std::invalid_argument("HAController read mask must be zero");
    if (!homeOrder_.accept(request.orderWire, atomicTick_)) return false;
    LineWork &work = work_[request.address];
    if (work.active) {
        if (work.waiting.size() >= queueDepth_) {
            actions_.push_back({ActionKind::Reject, request.address, request.requester,
                                request.requester, request.requestId, {}});
            return false;
        }
        work.waiting.push_back(request);
        return true;
    }
    Transaction txn;
    txn.request = request;
    txn.phase = Phase::Reconstruct;
    txn.overflow = true;
    txn.probePending = directory_.config().nodeCount == 64
        ? ~std::uint64_t{0} : (std::uint64_t{1} << directory_.config().nodeCount) - 1;
    work.active = txn;
    for (std::uint32_t node = 0; node < directory_.config().nodeCount; ++node)
        emit(ActionKind::Probe, *work.active, node, node);
    return true;
}

void HAController::emit(ActionKind kind, const Transaction &txn, std::uint32_t source,
                        std::uint32_t target, const Payload &data)
{
    actions_.push_back({kind, txn.request.address, source, target,
                        txn.request.requestId, data});
    actions_.back().atomicResult=txn.atomicResult;
}

void HAController::emit(ActionKind kind, const Transaction &txn, std::uint32_t source,
                        std::uint32_t target)
{
    emit(kind, txn, source, target, Payload{});
}

void HAController::start(LineWork &work, const Request &request)
{
    Transaction txn;
    txn.request = request;
    if(request.kind==RequestKind::Atomic && atomicLiveness_.continuation(request.atomicWire)) {
        txn.admission=atomicLiveness_.turn(request.address)->parent;
        atomicLiveness_.claim(request.address);
    } else if(atomicLiveness_.front(request.address)) txn.admission=atomicLiveness_.begin(request.address,atomicTick_);
    txn.cancelPending=request.kind==RequestKind::Atomic && atomicCancelled_.count(cc::glob::atomicKey(request.atomicWire));
    if(!directory_.contains(request.address)) {
        txn.phase=Phase::Reconstruct; txn.overflow=true;
        txn.probePending=directory_.config().nodeCount==64 ? ~std::uint64_t{0}:(std::uint64_t{1}<<directory_.config().nodeCount)-1;
        work.active=txn;
        for(std::uint32_t n=0;n<directory_.config().nodeCount;++n) emit(ActionKind::Probe,*work.active,n,n);
        return;
    }
    txn.oldSharers = directory_.sharers(request.address);
    work.active = txn;
    startKnown(work, *work.active);
}

void HAController::startKnown(LineWork &work, Transaction &txn)
{
    txn.phase = Phase::NeedDataAndInvalidates;
    using namespace cc::glob;
    if(txn.request.kind==RequestKind::Atomic &&
       txn.request.atomicWire.b.atomicReq.op==AtomicOp::StoreConditional) {
        const auto &m=txn.request.atomicWire;
        txn.claim=atomicReservations_.consume(txn.request.address,atomicKey(m).stream,
            m.b.atomicReq.reservationId,m.b.atomicReq.reservationEpoch,m.b.atomicReq.monitor,atomicTick_);
    }
    if(txn.request.kind==RequestKind::Write) for(const auto &token:atomicReservations_.revoke(txn.request.address)) {
        ++revokePermission_;
        txn.pendingReservationTokens.insert(token.id);
        emit(ActionKind::RevokeReservation,txn,token.holder.node,token.holder.node);
        actions_.back().token=token;
        actions_.back().token.reason=ReservationReleaseReason::Permission;
    }
    if(txn.request.kind==RequestKind::Atomic) {
        txn.phase=Phase::NeedAtomicRevoke;
        atomicEvent("ACCEPT",txn);
        std::cout << "[ATOMIC-INITIAL] home=" << txn.request.atomicWire.h.homeNode << ':' << txn.request.atomicWire.h.homeSocket
            << " state=" << (txn.overflow ? "HA_OVERFLOW" : txn.oldSharers==0 ? "HA_0" : popcount(txn.oldSharers)==1 ? "HA_1":"HA_MULTI")
            << " mask=" << txn.oldSharers << " line=" << txn.request.address << std::endl;
        if(popcount(txn.oldSharers)==1) {
            txn.dataSource=firstSet(txn.oldSharers);
            txn.dataPending=true;
            txn.phase=Phase::NeedAtomicData;
            emit(ActionKind::FetchOwner,txn,txn.dataSource,txn.request.requester);
            atomicEvent("OWNER_RECALL",txn);
        } else {
            txn.pendingInvalidates=txn.oldSharers;
            for(std::uint32_t n=0;n<directory_.config().nodeCount;++n)
                if(txn.pendingInvalidates & (std::uint64_t{1}<<n)) {
                    emit(ActionKind::Invalidate,txn,txn.request.requester,n);
                    atomicEvent("INV_SEND",txn);
                }
        }
        advanceAtomic(work);
        return;
    }
    const std::uint64_t requesterBit = std::uint64_t{1} << txn.request.requester;
    if (txn.request.kind == RequestKind::Read) {
        if (popcount(txn.oldSharers) == 1) {
            txn.dataPending = true;
            txn.dataSource = firstSet(txn.oldSharers);
            // If the sole owner already has a queued request on this line, its
            // local TBE cannot answer a recall: it is waiting for a grant that
            // Home cannot issue until this read completes. HA writes persist
            // before grant, so Home memory is authoritative for an ungranted
            // successor and the recall would be a circular wait.
            bool ownerWaiting = false;
            for (const auto &pending : work.waiting)
                if (pending.requester == txn.dataSource) {
                    ownerWaiting = true;
                    break;
                }
            if (ownerWaiting) {
                txn.dataSource = txn.request.requester;
                txn.fetchingMemory = true;
                txn.persistBeforeGrant = false;
                emit(ActionKind::FetchMemory, txn, txn.request.requester,
                     txn.request.requester);
            } else {
                // A singleton participant may be the dirty/latest owner,
                // including when it is also the requester. Probe it before
                // consulting Home memory; a successful clean/no-data response
                // explicitly permits the memory fallback below. A data-bearing
                // ReadShared recall downgrades the sole dirty owner into an
                // ordinary shared participant. Persist the latest line before
                // that distinction is lost, even for a self read.
                txn.persistBeforeGrant = true;
                emit(ActionKind::FetchOwner, txn, txn.dataSource,
                     txn.request.requester);
            }
        } else if (txn.oldSharers == 0 || popcount(txn.oldSharers) > 1) {
            txn.dataPending = true;
            txn.dataSource = txn.request.requester;
            txn.fetchingMemory = true;
            emit(ActionKind::FetchMemory, txn, txn.request.requester,
                 txn.request.requester);
        }
    } else {
        txn.partialWrite = txn.request.byteMask != ~std::uint64_t{0};
        txn.data = txn.request.data;
        // Invalidate every holder except the requester. A partial write that
        // must recall the sole owner already proves that holder is invalidated
        // by the recall itself, so it is not added again.
        txn.pendingInvalidates = txn.oldSharers & ~requesterBit;

        if (popcount(txn.oldSharers) == 1 &&
            firstSet(txn.oldSharers) == txn.request.requester) {
            // A partial payload is not a complete line just because its sender
            // is the only holder. Home may be stale and self-recall would wait
            // on this grant, so reject before persistence unless the endpoint
            // explicitly certified the uncovered bytes.
            if (txn.partialWrite && !txn.request.fullLineValid) {
                rejectUnavailable(work, true);
                return;
            }
            // Requester is the potential-latest singleton: it already owns the
            // newest line locally. Grant permission only (UseLocal) and never
            // self-recall (the requester is blocked on this grant). The request
            // carries the full merged line so Home can persist it and stay
            // authoritative for later readers.
            txn.grantMode = GrantMode::UseLocal;
            txn.pendingInvalidates = 0;
            // Persist the full merged line carried by the request so Home stays
            // authoritative for later readers. (The requester uploaded the full
            // line with explicit validity, so this is never a partial overwrite.)
            txn.persistBeforeGrant = true;
        } else if (txn.partialWrite) {
            txn.dataPending = true;
            if (popcount(txn.oldSharers) == 1) {
                // Sole other holder is the potential-latest owner: recall its
                // data to form the partial-write base. The recall invalidates
                // that holder, so it is removed from pendingInvalidates.
                txn.dataSource = firstSet(txn.oldSharers);
                txn.pendingInvalidates &= ~txn.oldSharers;
                txn.persistBeforeGrant = true;
                emit(ActionKind::FetchOwner, txn, txn.dataSource,
                     txn.request.requester);
            } else if (txn.oldSharers == 0) {
                // No holder: Home memory is the base.
                txn.dataSource = txn.request.requester;
                txn.fetchingMemory = true;
                txn.persistBeforeGrant = true;
                emit(ActionKind::FetchMemory, txn, txn.request.requester,
                     txn.request.requester);
            } else {
                // Multi-holder: Home memory is already authoritative for the
                // un-written bytes; the other holders are invalidated above.
                // Persist the merged result so Home is authoritative for later
                // readers once the holder set is no longer a singleton.
                txn.dataSource = txn.request.requester;
                txn.fetchingMemory = true;
                txn.persistBeforeGrant = true;
                emit(ActionKind::FetchMemory, txn, txn.request.requester,
                     txn.request.requester);
            }
        } else {
            // Full-line write: the new payload overwrites the whole line, so no
            // owner/memory base is needed. A sole other holder must still be
            // recalled (for invalidation) before Home hands exclusivity to the
            // writer, and the new line must be persisted so later readers see it.
            if (popcount(txn.oldSharers) == 1) {
                txn.dataSource = firstSet(txn.oldSharers);
                txn.pendingInvalidates |= txn.oldSharers;
                txn.dataPending = true;
                txn.persistBeforeGrant = true;
                emit(ActionKind::FetchOwner, txn, txn.dataSource,
                     txn.request.requester);
            } else {
                txn.persistBeforeGrant = true;
            }
        }

        for (std::uint32_t node = 0; node < directory_.config().nodeCount; ++node)
            if (txn.pendingInvalidates & (std::uint64_t{1} << node))
                emit(ActionKind::Invalidate, txn, txn.request.requester, node);
    }
    maybeGrant(work);
}

void HAController::maybeGrant(LineWork &work)
{
    Transaction &txn = *work.active;
    if (txn.phase != Phase::NeedDataAndInvalidates || txn.dataPending || txn.pendingInvalidates)
        return;
    if(!txn.pendingReservationTokens.empty()) return;
    // The ablation is write-only.  A singleton read still needs to publish a
    // recalled latest value before converting the directory state to shared.
    if (txn.persistBeforeGrant &&
        !(txn.request.kind == RequestKind::Write &&
          ablatePersistBeforeWriteGrant())) {
        emit(ActionKind::PersistMemory, txn, txn.dataSource, txn.request.requester, txn.data);
        txn.phase = Phase::NeedPersistence;
        return;
    }
    txn.persistBeforeGrant = false;
    // UseLocal carries no authoritative payload: the requester already holds
    // the latest line and must apply its own bytes locally. GrantData carries
    // the authoritative final line from Home.
    const bool carriesData = txn.grantMode == GrantMode::GrantData;
    emit(txn.request.kind == RequestKind::Read ? ActionKind::GrantRead : ActionKind::GrantWrite,
         txn, txn.request.requester, txn.request.requester,
         carriesData ? txn.data : Payload{});
    actions_.back().grantMode = txn.grantMode;
    txn.phase = Phase::NeedInstall;
}

void HAController::rejectUnavailable(LineWork &work, bool permanent)
{
    Transaction &txn = *work.active;
    emit(ActionKind::Reject, txn, txn.request.requester, txn.request.requester);
    actions_.back().permanentReject = permanent;
    finish(work, txn.request.address, permanent);
}

void HAController::finish(LineWork &work, std::uint64_t address, bool complete)
{
    if (complete && work.active && work.active->request.kind != RequestKind::Atomic)
    {
        const auto &m = work.active->request.orderWire;
        homeOrder_.completeTuple(cc::glob::CoherenceMessageType::HAPermissionReq,
            m.h.homeLinePa, m.h.srcNode, m.h.srcSocket, m.h.reqId,
            m.b.haPermissionReq.permissionEpoch);
    }
    work.active.reset();
    select(address);
}

cc::glob::AtomicKey HAController::fairKey(const Request &r) const {
    return r.kind==RequestKind::Atomic ? cc::glob::atomicKey(r.atomicWire):
        cc::glob::AtomicKey{{0,uint16_t(r.requester),0},r.requestId};
}

void HAController::select(std::uint64_t address) {
    auto found=work_.find(address); if(found==work_.end() || found->second.active) return;
    auto &work=found->second;
    for(auto i=work.waiting.begin();i!=work.waiting.end();++i) {
        if(!(i->kind==RequestKind::Atomic && atomicLiveness_.continuation(i->atomicWire)) &&
           !atomicLiveness_.eligible(address,fairKey(*i),i->kind==RequestKind::Atomic ? 0:1)) continue;
        auto next=*i; work.waiting.erase(i); start(work,next); return;
    }
    if(work.waiting.empty() && !atomicLiveness_.turn(address)) work_.erase(found);
}

void HAController::accept(const Event &event)
{
    validateAddressNode(event.address, event.node);
    if (event.kind == EventKind::PeerExit) {
        const std::uint64_t departed = std::uint64_t{1} << event.node;
        for (std::uint64_t i = 0; i < directory_.lineCount(); ++i) {
            const std::uint64_t pa = directory_.addressOf(i);
            const std::uint64_t sharers = directory_.sharers(pa);
            if (sharers == departed)
                unavailable_[static_cast<std::size_t>(i)] = 1; // latest copy was lost
            else if (sharers & departed)
                directory_.setSharers(pa, sharers & ~departed); // Home memory is latest
        }
        std::vector<std::uint64_t> reconstructed;
        for (auto &item : work_) {
            if (!item.second.active) continue;
            Transaction &active = *item.second.active;
            active.pendingInvalidates &= ~departed;
            active.probePending &= ~departed;
            if (active.phase == Phase::Reconstruct && !active.probePending)
                reconstructed.push_back(item.first);
            if (active.dataPending && active.dataSource == event.node) {
                active.dataPending = true;
                active.dataSource = event.node; // poison; reject below after iteration
            }
        }
        std::vector<std::uint64_t> reject;
        for (const auto &item : work_)
            if (item.second.active && item.second.active->dataPending &&
                item.second.active->dataSource == event.node &&
                item.second.active->phase != Phase::Reconstruct) reject.push_back(item.first);
        for (std::uint64_t pa : reject) {
            auto found = work_.find(pa);
            if (found != work_.end() && found->second.active)
                rejectUnavailable(found->second, true);
        }
        for (std::uint64_t pa : reconstructed) {
            auto found = work_.find(pa);
            if (found == work_.end() || !found->second.active ||
                found->second.active->phase != Phase::Reconstruct) continue;
            Transaction &txn = *found->second.active;
            txn.oldSharers = txn.reconstructed;
            if (txn.reconstructOnly) {
                directory_.setSharers(pa, txn.reconstructed);
                emit(ActionKind::Commit, txn, event.node, event.node);
                emit(ActionKind::Release, txn, event.node, event.node);
                finish(found->second, pa);
            } else startKnown(found->second, txn);
        }
        return;
    }

    if (event.kind == EventKind::Writeback) {
        // A publication may satisfy a destructive atomic predecessor, but may
        // never race an already evaluated RMW buffer.
        auto atomic=work_.find(event.address);
        if(atomic!=work_.end() && atomic->second.active &&
           atomic->second.active->request.kind==RequestKind::Atomic &&
           atomic->second.active->atomicEvaluated) return;
        if (!directory_.contains(event.address) || !event.data.valid) return;
        if (writebacks_.find(event.address) != writebacks_.end()) return;
        if (!homeOrder_.accept(event.orderWire, atomicTick_)) return;
        Transaction wire;
        wire.request = {event.address, event.node, RequestKind::Write,
                        event.requestId, event.data};
        emit(ActionKind::PersistMemory, wire, event.node, event.node, event.data);
        writebacks_[event.address] = {event.node, event.requestId, event.data,
                                      event.present, event.memoryOnly, event.orderWire};
        return;
    }
    if (event.kind == EventKind::WritebackFailed) {
        auto wb = writebacks_.find(event.address);
        if (wb != writebacks_.end() && wb->second.node == event.node &&
            wb->second.requestId == event.requestId)
            writebacks_.erase(wb);
        return;
    }
    if (event.kind == EventKind::PersistenceComplete) {
        auto wb = writebacks_.find(event.address);
        if (wb != writebacks_.end() && wb->second.node == event.node &&
            wb->second.requestId == event.requestId) {
            // A release describes this node only. Other nodes may still
            // hold clean copies; publication must not erase their bits.
            if (!wb->second.memoryOnly)
                directory_.set(event.address, event.node, wb->second.retain);
            unavailable_[static_cast<std::size_t>(directory_.lineIndex(event.address))] = 0;
            homeOrder_.complete(wb->second.orderWire);
            writebacks_.erase(wb);
            return;
        }
    }
    if (event.kind == EventKind::Evict) {
        auto wb = writebacks_.find(event.address);
        if (wb != writebacks_.end() && wb->second.node == event.node)
            wb->second.retain = false;
        else if (directory_.contains(event.address)) directory_.set(event.address, event.node, false);
        return;
    }

    auto found = work_.find(event.address);
    if (found == work_.end() || !found->second.active) return;
    LineWork &work = found->second;
    Transaction &txn = *work.active;
    if (event.requestId != txn.request.requestId) return;
    if(event.kind==EventKind::ReservationAck) {
        txn.pendingReservationTokens.erase(event.token);
        if(txn.request.kind==RequestKind::Atomic) advanceAtomic(work); else maybeGrant(work);
        return;
    }
    if (event.kind == EventKind::Unavailable) {
        if (directory_.contains(event.address))
            unavailable_[static_cast<std::size_t>(directory_.lineIndex(event.address))] = 1;
        rejectUnavailable(work, true);
        return;
    }
    if (event.kind == EventKind::RetryableBusy) {
        if(txn.request.kind==RequestKind::Atomic) return;
        // Admission can reject only before coherence state has been disturbed.
        // Once owner data or an invalidation ack has been accepted, keep the
        // transaction alive; the adapter retries the same DSM operation.
        if (!txn.destructiveAccepted &&
            txn.phase == Phase::NeedDataAndInvalidates) {
            rejectUnavailable(work, false);
        }
        return;
    }
    const std::uint64_t nodeBit = std::uint64_t{1} << event.node;

    if (txn.phase == Phase::Reconstruct) {
        if (event.kind != EventKind::ProbeResponse || !(txn.probePending & nodeBit)) return;
        txn.probePending &= ~nodeBit;
        if (event.present) txn.reconstructed |= nodeBit;
        if (!txn.probePending) {
            txn.oldSharers = txn.reconstructed;
            if (txn.reconstructOnly) {
                directory_.setSharers(event.address, txn.reconstructed);
                emit(ActionKind::Commit, txn, event.node, event.node);
                emit(ActionKind::Release, txn, event.node, event.node);
                finish(work, event.address);
            } else startKnown(work, txn);
        }
        return;
    }
    if(txn.request.kind==RequestKind::Atomic) {
        if(event.kind==EventKind::OwnerData && txn.dataPending &&
           event.node==txn.dataSource && event.data.valid) {
            txn.data=event.data; txn.dataPending=false;
            txn.destructiveAccepted=true;
            atomicEvent("DATA_READY",txn);
        } else if(event.kind==EventKind::OwnerNoData && txn.dataPending &&
                  event.node==txn.dataSource && !txn.fetchingMemory) {
            txn.dataSource=txn.request.requester; txn.fetchingMemory=true;
            emit(ActionKind::FetchMemory,txn,txn.dataSource,txn.request.requester);
        } else if(event.kind==EventKind::InvalidateAck && (txn.pendingInvalidates & nodeBit)) {
            txn.pendingInvalidates &= ~nodeBit; txn.destructiveAccepted=true;
            atomicEvent("INV_ACK",txn);
        } else if(event.kind==EventKind::PersistenceComplete &&
                  txn.phase==Phase::NeedAtomicPublish) {
            txn.phase=Phase::AtomicCommit;
            atomicEvent("PUBLISH_DONE",txn);
            commitAtomic(work); return;
        }
        advanceAtomic(work); return;
    }
    if (event.kind == EventKind::OwnerData && txn.dataPending &&
        event.node == txn.dataSource && event.data.valid) {
        if (txn.oldSharers & nodeBit) txn.destructiveAccepted = true;
        txn.dataPending = false;
        if(txn.request.kind==RequestKind::Read) txn.data=event.data;
        if (txn.partialWrite) {
            // Merge the recalled owner line with this request's written bytes.
            txn.data = event.data;
            for (unsigned i = 0; i < 64; ++i)
                if (txn.request.byteMask & (std::uint64_t{1} << i))
                    txn.data.bytes[i] = txn.request.data.bytes[i];
            txn.data.valid = true;
        }
        // Full-line write: the recalled owner data is only used to complete the
        // holder's invalidation; it must NOT replace this request's new payload.
        maybeGrant(work);
    } else if (event.kind == EventKind::OwnerNoData && txn.dataPending &&
               event.node == txn.dataSource && !txn.fetchingMemory) {
        // The recall completed and established that this was a clean
        // presence-only participant.  Home memory is therefore authoritative.
        // Do not issue the recall again if the asynchronous memory access is
        // subsequently busy.
        txn.destructiveAccepted = true;
        // The recalled holder had no data, so Home memory holds the base. For a
        // write, merging and persisting makes Home authoritative for later
        // readers; a read needs no persist. Keep the holder bit so a later
        // write still invalidates that node (a no-data recall does not prove the
        // copy was dropped).
        const bool isWrite = txn.request.kind == RequestKind::Write;
        txn.dataSource = txn.request.requester;
        txn.fetchingMemory = true;
        txn.persistBeforeGrant = isWrite;
        emit(ActionKind::FetchMemory, txn, txn.request.requester,
             txn.request.requester);
    } else if (event.kind == EventKind::InvalidateAck && (txn.pendingInvalidates & nodeBit)) {
        txn.destructiveAccepted = true;
        txn.pendingInvalidates &= ~nodeBit;
        maybeGrant(work);
    } else if (event.kind == EventKind::PersistenceComplete &&
               txn.phase == Phase::NeedPersistence) {
        if (!txn.overflow)
            unavailable_[static_cast<std::size_t>(directory_.lineIndex(event.address))] = 0;
        txn.persistBeforeGrant = false;
        txn.phase = Phase::NeedDataAndInvalidates;
        maybeGrant(work);
    } else if (event.kind == EventKind::InstallAck && txn.phase == Phase::NeedInstall &&
               event.node == txn.request.requester) {
        const std::uint64_t requesterBit = std::uint64_t{1} << txn.request.requester;
        const std::uint64_t committed = txn.request.kind == RequestKind::Write
            ? requesterBit : txn.oldSharers | requesterBit;
        if (!txn.overflow) directory_.setSharers(event.address, committed);
        ++atomicEpochs_[event.address];
        emit(ActionKind::Commit, txn, event.node, event.node);
        emit(ActionKind::Release, txn, event.node, event.node);
        finish(work, event.address);
    }
}

HAController::Action HAController::popAction()
{
    if (actions_.empty()) throw std::underflow_error("HAController action queue is empty");
    Action result = actions_.front(); actions_.pop_front(); return result;
}

std::size_t HAController::queued(std::uint64_t address) const
{
    auto found = work_.find(address);
    return found == work_.end() ? 0 : found->second.waiting.size();
}

bool HAController::busy(std::uint64_t address) const
{
    auto found = work_.find(address);
    return found != work_.end() && found->second.active.has_value();
}

bool HAController::retryTransient(std::uint64_t address, std::uint64_t requestId)
{
    auto found = work_.find(address);
    if (found == work_.end() || !found->second.active ||
        found->second.active->request.requestId != requestId)
        return false;
    Transaction &txn = *found->second.active;
    if(txn.phase==Phase::NeedAtomicPublish) {
        emit(ActionKind::PersistMemory,txn,txn.dataSource,txn.request.requester,txn.data);
        return true;
    }
    if (txn.phase == Phase::NeedPersistence) {
        emit(ActionKind::PersistMemory, txn, txn.dataSource,
             txn.request.requester, txn.data);
        return true;
    }
    if (txn.dataPending && txn.fetchingMemory) {
        emit(ActionKind::FetchMemory, txn, txn.request.requester,
             txn.request.requester);
        return true;
    }
    return false;
}

bool HAController::beginBroadcastReconstruction(std::uint64_t address, std::uint64_t requestId)
{
    (void)directory_.lineIndex(address);
    if (!requestId) throw std::invalid_argument("HAController requestId zero is reserved");
    LineWork &work = work_[address];
    if (work.active) return false;
    Transaction txn;
    txn.request = {address, 0, RequestKind::Read, requestId};
    txn.phase = Phase::Reconstruct;
    txn.reconstructOnly = true;
    txn.probePending = directory_.config().nodeCount == 64
        ? ~std::uint64_t{0} : (std::uint64_t{1} << directory_.config().nodeCount) - 1;
    work.active = txn;
    for (std::uint32_t node = 0; node < directory_.config().nodeCount; ++node)
        emit(ActionKind::Probe, *work.active, node, node);
    return true;
}

void HAController::advanceAtomic(LineWork &work)
{
    using namespace cc::glob;
    auto &t=*work.active;
    if(t.pendingInvalidates || t.dataPending || !t.pendingReservationTokens.empty() || t.phase==Phase::NeedAtomicPublish) return;
    if(!t.data.valid) {
        t.phase=Phase::NeedAtomicData; t.fetchingMemory=t.dataPending=true;
        t.dataSource=t.request.requester;
        emit(ActionKind::FetchMemory,t,t.dataSource,t.request.requester); return;
    }
    if(!t.atomicEvaluated) {
        t.atomicResult=evaluateAtomic(t.request.atomicWire.b.atomicReq,t.data.bytes.data(),t.claim.valid);
        t.atomicResult.predecessorEpoch=atomicEpochs_[t.request.address];
        t.atomicResult.committedEpoch=t.atomicResult.predecessorEpoch+1;
        t.atomicEvaluated=true; atomicEvent("EVALUATE",t);
        if(t.atomicResult.didWrite) for(const auto &token:atomicReservations_.revoke(t.request.address)) {
            ++revokeWrite_;
            t.pendingReservationTokens.insert(token.id);
            emit(ActionKind::RevokeReservation,t,token.holder.node,token.holder.node);
            actions_.back().token=token;
            actions_.back().token.reason=ReservationReleaseReason::Write;
        }
    }
    if(!t.pendingReservationTokens.empty()) return;
    t.phase=Phase::NeedAtomicPublish;
    emit(ActionKind::PersistMemory,t,t.dataSource,t.request.requester,t.data);
}

void HAController::commitAtomic(LineWork &work)
{
    using namespace cc::glob;
    auto &t=*work.active;
    if(t.pendingInvalidates || t.dataPending || !t.atomicEvaluated)
        throw std::logic_error("HA atomic commit before revoke/data");
    if(!t.overflow) directory_.setSharers(t.request.address,0);
    atomicEpochs_[t.request.address]=t.atomicResult.committedEpoch;
    if(t.request.atomicWire.b.atomicReq.op==AtomicOp::ReserveRead) {
        ++llCommits_;
        if(t.cancelPending) {
            atomicReservations_.releaseCredit(atomicKey(t.request.atomicWire));
            atomicReplay_.releaseContinuation(atomicKey(t.request.atomicWire));
            t.atomicResult.status=AtomicStatus::Cancelled;
        } else {
        auto token=atomicReservations_.reserve(t.request.address,atomicKey(t.request.atomicWire).stream,
            t.atomicResult.committedEpoch,atomicTick_,t.request.atomicWire.b.atomicReq.monitor,atomicKey(t.request.atomicWire));
        if(!token.id) throw std::logic_error("HA reservation credit lost");
        t.atomicResult.reservationId=token.id;
        t.atomicResult.turnGeneration=atomicLiveness_.protect(t.request.address,t.admission,token,atomicTick_);
        atomicReservations_.setGeneration(token.id,t.atomicResult.turnGeneration);
        }
    } else if(t.request.atomicWire.b.atomicReq.op==AtomicOp::StoreConditional) {
        ++scAttempts_; scSuccess_+=t.atomicResult.success;
        if(t.claim.valid) {
            atomicLiveness_.release(t.request.address,t.claim.token.ll);
            atomicReplay_.releaseContinuation(t.claim.token.ll);
        }
    }
    t.atomicResult.requestId=t.request.atomicWire.h.reqId;
    writeCommits_+=t.atomicResult.didWrite;
    atomicLiveness_.returned(t.request.atomicWire,t.atomicResult.success);
    atomicReplay_.commit(t.request.atomicWire,t.atomicResult);
    homeOrder_.atomicCommitted(t.request.atomicWire);
    atomicEvent("COMMIT",t);
    emit(ActionKind::AtomicResult,t,t.request.requester,t.request.requester);
    emit(ActionKind::Release,t,t.request.requester,t.request.requester);
    finish(work,t.request.address);
}

bool HAController::processAtomicAck(const cc::glob::CoherenceMessage &m)
{
    const bool ok=atomicReplay_.retire({m.b.atomicAck.sessionId,m.h.srcNode,m.h.srcSocket},m.b.atomicAck.retireThrough);
    if (ok) homeOrder_.atomicAck(m);
    for(const char *phase:{"RESULT_ACK","RETIRE"})
        std::cout << "[ATOMIC-ACK] phase=" << phase << " home=" << m.h.homeNode << ':' << m.h.homeSocket
            << " session=" << m.b.atomicAck.sessionId << " node=" << m.h.srcNode << " socket=" << m.h.srcSocket
             << " retireThrough=" << m.b.atomicAck.retireThrough << " valid=" << ok << " replay=" << atomicReplay_.occupancy() << std::endl;
    return ok;
}

void HAController::atomicEvent(const char *phase,const Transaction &t)
{
    const auto &m=t.request.atomicWire;
    const auto &d=m.b.atomicReq;
    std::cout << "[ATOMIC] phase=" << phase << " eventSeq=" << ++atomicEventSeq_
        << " tick=" << atomicTick_ << " home=" << m.h.homeNode << ":" << m.h.homeSocket
        << " session=" << d.sessionId << " node=" << m.h.srcNode
        << " socket=" << m.h.srcSocket << " reqId=" << m.h.reqId
        << " line=" << m.h.homeLinePa << " offset=" << unsigned(d.offset)
        << " size=" << unsigned(d.size) << " op=" << unsigned(d.op)
        << " compare=" << d.compare << " operand=" << d.operand
        << " old=" << t.atomicResult.oldValue
        << " new=" << cc::glob::decodeLE(t.data.bytes.data()+d.offset,d.size)
        << " predecessor=" << t.atomicResult.predecessorEpoch
        << " epoch=" << t.atomicResult.committedEpoch
        << " success=" << unsigned(t.atomicResult.success)
        << " didWrite=" << unsigned(t.atomicResult.didWrite)
        << " pendingMask=" << t.pendingInvalidates
        << " ownerReleased=" << !t.dataPending
        << " dataVisible=" << (t.phase==Phase::AtomicCommit)
        << " cpu=" << d.monitor.cpu << " context=" << d.monitor.context
        << " contextGeneration=" << d.monitor.generation
        << " token=" << (t.atomicResult.reservationId ? t.atomicResult.reservationId:d.reservationId)
        << " tokenEpoch=" << (d.op==cc::glob::AtomicOp::ReserveRead ? t.atomicResult.committedEpoch:d.reservationEpoch)
        << " ticket=" << t.admission.ticket << " turnGeneration=" << t.atomicResult.turnGeneration
        << " stage=" << unsigned(t.phase) << " claim=" << t.claim.valid
        << " seq_cpu=" << d.monitor.cpu << " generation=" << d.monitor.generation
        << " ll_req_id=" << (d.op==cc::glob::AtomicOp::ReserveRead ? m.h.reqId:t.claim.token.ll.reqId)
        << " token_epoch=" << (d.op==cc::glob::AtomicOp::ReserveRead ? t.atomicResult.committedEpoch:d.reservationEpoch)
        << " turn_generation=" << t.atomicResult.turnGeneration << " status=" << unsigned(t.atomicResult.status)
        << " cancel_pending=" << t.cancelPending << " reservation_credit=" << atomicReservations_.reserved()
        << " continuation_credit=" << atomicReplay_.continuationOccupancy() << std::endl;
}

void HAController::setAtomicTick(std::uint64_t tick) {
    atomicTick_=tick;
    for(const auto &token:atomicReservations_.expire(tick)) {
        ++revokeExpiry_; atomicLiveness_.release(token.line,token.ll,true);
        atomicReplay_.releaseContinuation(token.ll);
        actions_.push_back({ActionKind::RevokeReservation,token.line,token.holder.node,token.holder.node,0,{}});
        actions_.back().token=token;
        actions_.back().token.reason=cc::glob::ReservationReleaseReason::Expiry;
        select(token.line);
    }
    if(tick>=lastState_+100000000) { lastState_=tick; logAtomicState(); }
}

void HAController::processReservationRelease(const cc::glob::CoherenceMessage &m) {
    using namespace cc::glob;
    const auto &r=m.b.reservationRelease;
    const AtomicKey ll{{r.sessionId,m.h.srcNode,m.h.srcSocket},r.llReqId};
    auto *turn=atomicLiveness_.turn(m.h.homeLinePa);
    const bool llMatch=turn && turn->parent.key==ll;
    const bool monitorMatch=turn && turn->parent.monitor==r.monitor;
    const bool tokenMatch=turn && turn->token.id==r.token && turn->token.epoch==r.tokenEpoch;
    const bool claimed=turn && turn->claimed;
    auto before=work_.find(m.h.homeLinePa);
    const bool cancelBefore=atomicCancelled_.count(ll) ||
        (before!=work_.end() && before->second.active && before->second.active->cancelPending);
    if(turn && !turn->claimed && turn->parent.key==ll && turn->parent.monitor==r.monitor &&
       (!r.turnGeneration || r.turnGeneration==turn->generation)) {
        const auto token=atomicReservations_.cancel(ll,r.monitor,r.token,r.tokenEpoch);
        if(token.id) {
            ++revokeOwner_; atomicLiveness_.release(token.line,ll); atomicReplay_.releaseContinuation(ll);
            actions_.push_back({ActionKind::RevokeReservation,token.line,token.holder.node,token.holder.node,0,{}});
            actions_.back().token=token;
        }
    }
    if(!r.token) atomicCancelled_.insert(ll);
    auto a=work_.find(m.h.homeLinePa);
    if(a!=work_.end() && a->second.active && a->second.active->request.kind==RequestKind::Atomic &&
       atomicKey(a->second.active->request.atomicWire)==ll && a->second.active->request.atomicWire.b.atomicReq.monitor==r.monitor)
        a->second.active->cancelPending=true;
    std::cout << "[ATOMIC-RELEASE] node=" << m.h.srcNode << " socket=" << m.h.srcSocket
        << " seq_cpu=" << r.monitor.cpu << " context=" << r.monitor.context << " generation=" << r.monitor.generation
        << " line=" << m.h.homeLinePa << " session=" << r.sessionId << " ll_req_id=" << r.llReqId
        << " token=" << r.token << " token_epoch=" << r.tokenEpoch << " turn_generation=" << r.turnGeneration
        << " release_reason=" << unsigned(r.reason) << " ll_match=" << llMatch << " monitor_match=" << monitorMatch
        << " token_match=" << tokenMatch << " claimed=" << claimed << " cancel_pending_before=" << cancelBefore
        << " cancel_pending_after=" << (atomicCancelled_.count(ll) ||
            (a!=work_.end() && a->second.active && a->second.active->cancelPending)) << std::endl;
    select(m.h.homeLinePa);
}

void HAController::logAtomicState() {
    size_t active=0,revokes=0,ordinary=0,waiting=0,install=0,persist=writebacks_.size();
    for (const auto &w : work_) waiting += w.second.waiting.size();
    for(const auto &w:work_) if(w.second.active) {
        active+=w.second.active->request.kind==RequestKind::Atomic;
        ordinary+=w.second.active->request.kind!=RequestKind::Atomic;
        revokes+=w.second.active->pendingReservationTokens.size();
        install += w.second.active->phase == Phase::NeedInstall;
        persist += w.second.active->phase == Phase::NeedPersistence ||
                   w.second.active->phase == Phase::NeedAtomicPublish;
    }
    std::cout << "[UBCC-STATE] controller=ha tick=" << atomicTick_ << " outstanding=" << ordinary
        << " pending_requesters=" << waiting << " resident_waiters=0 tombstones=0 atomic_active=" << active
        << " atomic_waiters=" << atomicLiveness_.waiters() << " atomic_replay_inflight=" << atomicReplay_.inflight()
        << " atomic_replay_done=" << atomicReplay_.occupancy()-atomicReplay_.inflight()
        << " atomic_revokes_pending=" << revokes << " atomic_tokens=" << atomicReservations_.occupancy()
        << " atomic_turns=" << atomicLiveness_.turns() << " atomic_continuation_credits=" << atomicReplay_.continuationOccupancy()
        << " pending_release=0 cpu_pending_atomics=0 ll_commits=" << llCommits_ << " sc_attempts=" << scAttempts_
        << " sc_success=" << scSuccess_ << " sc_fail_invalid=" << scAttempts_-scSuccess_
        << " sc_fail_expired=" << revokeExpiry_ << " write_commits=" << writeCommits_ << " atomic_replays=" << replays_
        << " revoke_write=" << revokeWrite_ << " revoke_permission=" << revokePermission_
        << " revoke_owner=" << revokeOwner_ << " revoke_expiry=" << revokeExpiry_
        << " turn_grants=" << atomicLiveness_.grants << " turn_releases=" << atomicLiveness_.releases
        << " turn_expiries=" << atomicLiveness_.expiries << " max_age=" << atomicLiveness_.maxAge << " max_bypass=0" << std::endl;
    for(const auto &p:atomicLiveness_.monitors) std::cout << "[ATOMIC-MONITOR] node=" << std::get<1>(p.first)
        << " socket=" << std::get<2>(p.first) << " cpu=" << std::get<3>(p.first).cpu
        << " context=" << std::get<3>(p.first).context << " generation=" << std::get<3>(p.first).generation
        << " accepted=" << p.second.accepted << " returned=" << p.second.returned << " success=" << p.second.success << std::endl;
    std::cout << "[HOME-ORDER-STATE] controller=ha tick=" << atomicTick_
        << " install_pending=" << install << " persistence_pending=" << persist
        << ' ' << outerOrderResponsibilities() << std::endl;
    std::cout << homeOrder_.detail(atomicTick_);
}

std::string HAController::responsibilitySnapshot(uint16_t home, uint16_t socket, bool final) const
{
    size_t ordinary = 0, active = 0, queued = 0, install = 0, persistence = writebacks_.size(), revokes = 0;
    for (const auto &w : work_) {
        queued += w.second.waiting.size();
        if (!w.second.active) continue;
        const auto &t = *w.second.active;
        ordinary += t.request.kind != RequestKind::Atomic;
        active += t.request.kind == RequestKind::Atomic;
        install += t.phase == Phase::NeedInstall;
        persistence += t.phase == Phase::NeedPersistence || t.phase == Phase::NeedAtomicPublish;
        revokes += t.pendingReservationTokens.size();
    }
    std::ostringstream out;
    out << "[HOME-STATE] controller=ha home=" << home << ':' << socket
        << " node=" << home << " socket=" << socket << " final=" << final << " tick=" << atomicTick_
        << " outstanding=" << ordinary << " pending_requesters=" << queued
        << " resident_waiters=0 tombstones=0 install_pending=" << install
        << " persistence_pending=" << persistence << " atomic_active=" << active
        << " atomic_waiters=" << atomicLiveness_.waiters() << " atomic_revokes_pending=" << revokes
        << " atomic_replay_inflight=" << atomicReplay_.inflight()
        << " atomic_replay_done=" << atomicReplay_.occupancy() - atomicReplay_.inflight()
        << " atomic_tokens=" << atomicReservations_.occupancy()
        << " atomic_turns=" << atomicLiveness_.turns()
        << " atomic_continuation_credits=" << atomicReplay_.continuationOccupancy()
        << " pending_clear=0 pending_install=" << install
        << " pending_publication=" << persistence
        << " pending_fences=" << outerOrderSnapshot().fences + outerOrderSnapshot().terminal
        << ' ' << outerOrderResponsibilities();
    return out.str();
}

} // namespace cc::ha
