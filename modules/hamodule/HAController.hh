#ifndef CC_EP_HAMODULE_HA_CONTROLLER_HH
#define CC_EP_HAMODULE_HA_CONTROLLER_HH

#include "modules/hamodule/FlatBitmapDirectory.hh"
#include "protocol/AtomicRmw.hh"
#include "protocol/AtomicReservation.hh"
#include "protocol/AtomicLiveness.hh"
#include "modules/ubiomodule/ubio_types.hh"

#include <cstddef>
#include <cstdint>
#include <array>
#include <deque>
#include <optional>
#include <unordered_map>
#include <vector>

namespace cc::ha {

class HAController {
  public:
    enum class RequestKind { Read, Write, Atomic };
    enum class EventKind {
        OwnerData, OwnerNoData, InvalidateAck, InstallAck, ProbeResponse, Writeback,
        WritebackFailed, PersistenceComplete, RetryableBusy, Unavailable,
        Evict, PeerExit, ReservationAck
    };
    enum class ActionKind {
        FetchOwner, FetchMemory, Invalidate, GrantRead, GrantWrite, Probe,
        PersistMemory, Commit, Release, Reject, AtomicResult, RevokeReservation
    };

    // How a grant should be consumed by the requester.
    //   GrantData: the payload carries the authoritative final line.
    //   UseLocal : the requester is the singleton holder; it already owns the
    //              latest line locally, so the grant is permission-only and
    //              must not carry fabricated/partial bytes.
    enum class GrantMode : std::uint8_t { GrantData = 0, UseLocal = 1 };

    // This is deliberately the same shape for transactions, events, and
    // actions so an adapter can copy it directly to/from a 64-byte wire beat.
    struct Payload {
        std::array<std::uint8_t, 64> bytes{};
        bool valid = false;

        Payload() : bytes{}, valid(false) {}
        Payload(const std::array<std::uint8_t, 64> &bytes_, bool valid_)
            : bytes(bytes_), valid(valid_) {}
        static Payload fromU64(std::uint64_t value);
        bool operator==(const Payload &other) const noexcept
        { return valid == other.valid && bytes == other.bytes; }
    };

    struct Request {
        std::uint64_t address;
        std::uint32_t requester;
        RequestKind kind;
        std::uint64_t requestId;
        Payload data{};
        std::uint64_t byteMask = 0;
        // Distinct from data.valid: uncovered bytes are valid only when the
        // endpoint explicitly uploaded its complete local line.
        bool fullLineValid = false;
        cc::glob::CoherenceMessage atomicWire;
        cc::glob::CoherenceMessage orderWire;

        Request(std::uint64_t address_ = 0, std::uint32_t requester_ = 0,
                RequestKind kind_ = RequestKind::Read, std::uint64_t requestId_ = 0)
            : address(address_), requester(requester_), kind(kind_),
              requestId(requestId_), data(), byteMask(0)
        {}
        Request(std::uint64_t address_, std::uint32_t requester_,
                RequestKind kind_, std::uint64_t requestId_, Payload data_)
            : address(address_), requester(requester_), kind(kind_),
              requestId(requestId_), data(data_),
              byteMask(kind_ == RequestKind::Write ? ~std::uint64_t{0} : 0)
        {}
        Request(std::uint64_t address_, std::uint32_t requester_,
                RequestKind kind_, std::uint64_t requestId_, Payload data_,
                 std::uint64_t byteMask_, bool fullLineValid_ = false)
            : address(address_), requester(requester_), kind(kind_),
              requestId(requestId_), data(data_), byteMask(byteMask_),
              fullLineValid(fullLineValid_) {}
    };
    struct Event {
        EventKind kind = EventKind::InstallAck;
        std::uint64_t address = 0;
        std::uint32_t node = 0;
        std::uint64_t requestId = 0;
        Payload data{};
        bool present = false;
        bool dirty = false;
        // HN publication changes memory, not the node holder lease.
        bool memoryOnly = false;
        std::uint64_t token = 0;
        cc::glob::CoherenceMessage orderWire;
    };
    struct Action {
        ActionKind kind;
        std::uint64_t address;
        std::uint32_t source;
        std::uint32_t target;
        std::uint64_t requestId;
        Payload data{};
        bool permanentReject = false;
        // Only meaningful for GrantRead/GrantWrite.
        GrantMode grantMode = GrantMode::GrantData;
        cc::glob::UBAtomicRespBody atomicResult;
        cc::glob::ReservationToken token;
    };
    struct Config {
        FlatBitmapDirectory::Config directory;
        std::size_t perAddressQueueDepth = 32;
    };

    explicit HAController(const Config &config);
    const FlatBitmapDirectory &directory() const noexcept { return directory_; }
    FlatBitmapDirectory &directoryForTest() noexcept { return directory_; }

    bool submit(const Request &request);
    void accept(const Event &event);
    bool hasAction() const noexcept { return !actions_.empty(); }
    Action popAction();
    std::size_t queued(std::uint64_t address) const;
    bool busy(std::uint64_t address) const;
    bool retryTransient(std::uint64_t address, std::uint64_t requestId);
    void setAtomicTick(std::uint64_t tick);
    bool processAtomicAck(const cc::glob::CoherenceMessage &ack);
    void processReservationRelease(const cc::glob::CoherenceMessage &request);
    void logAtomicState();
    bool processOuterFence(const cc::glob::CoherenceMessage &request) {
        return homeOrder_.processFence(request, atomicTick_);
    }
    template<class Sender> void pumpOuterFences(uint16_t home, uint16_t socket, Sender sender) {
        homeOrder_.pump(home, socket, sender);
    }
    cc::order::HomeOrder::Snapshot outerOrderSnapshot() const { return homeOrder_.snapshot(atomicTick_); }
    std::string outerOrderResponsibilities() const { return homeOrder_.describe(atomicTick_); }
    std::string responsibilitySnapshot(uint16_t home, uint16_t socket, bool final = false) const;
    bool replayOuterOrder(const cc::glob::CoherenceMessage &request,
                          cc::glob::CoherenceMessage &response) const {
        return homeOrder_.replay(request, response);
    }
    bool completedOuterInstall(const cc::glob::CoherenceMessage &ack) const {
        return homeOrder_.completedTuple(cc::glob::CoherenceMessageType::HAPermissionReq,
            ack.h.homeLinePa, ack.h.srcNode, ack.h.srcSocket, ack.h.reqId,
            ack.b.haPermissionAck.permissionEpoch);
    }
    bool acceptOuterOrder(const cc::glob::CoherenceMessage &request) {
        return homeOrder_.accept(request, atomicTick_);
    }
    void rememberOuterResponse(const cc::glob::CoherenceMessage &request,
                               const cc::glob::CoherenceMessage &response) {
        homeOrder_.rememberResponse(request, response);
    }

    // Used after bounded tracking overflow or uncertain peer state.  Probe
    // responses reconstruct the line's exact bitmap entirely in transient
    // state; only the N-bit result is persisted.
    bool beginBroadcastReconstruction(std::uint64_t address, std::uint64_t requestId);
    bool submitOverflow(const Request &request);

  private:
    cc::order::HomeOrder homeOrder_;
    enum class Phase { NeedDataAndInvalidates, NeedPersistence, NeedInstall, Reconstruct,
                       NeedAtomicRevoke, NeedAtomicData, NeedAtomicPublish, AtomicCommit };
    struct Transaction {
        cc::glob::AtomicLiveness::Parent admission;
        bool cancelPending = false;
        Request request;
        Phase phase = Phase::NeedDataAndInvalidates;
        std::uint64_t oldSharers = 0;
        std::uint64_t pendingInvalidates = 0;
        std::uint64_t probePending = 0;
        std::uint64_t reconstructed = 0;
        bool dataPending = false;
        std::uint32_t dataSource = 0;
        Payload data{};
        bool overflow = false;
        bool reconstructOnly = false;
        bool persistBeforeGrant = false;
        bool partialWrite = false;
        bool destructiveAccepted = false;
        bool fetchingMemory = false;
        GrantMode grantMode = GrantMode::GrantData;
        bool atomicEvaluated = false;
        std::set<std::uint64_t> pendingReservationTokens;
        cc::glob::ValidatedClaim claim;
        cc::glob::UBAtomicRespBody atomicResult;
    };
    struct LineWork {
        std::optional<Transaction> active;
        std::deque<Request> waiting;
    };
    struct PendingWriteback {
        std::uint32_t node = 0;
        std::uint64_t requestId = 0;
        Payload data{};
        bool retain = false;
        bool memoryOnly = false;
        cc::glob::CoherenceMessage orderWire;
    };

    void validateAddressNode(std::uint64_t address, std::uint32_t node) const;
    void start(LineWork &work, const Request &request);
    void startKnown(LineWork &work, Transaction &txn);
    void maybeGrant(LineWork &work);
    void finish(LineWork &work, std::uint64_t address, bool complete = true);
    void emit(ActionKind kind, const Transaction &txn, std::uint32_t source,
              std::uint32_t target);
    void emit(ActionKind kind, const Transaction &txn, std::uint32_t source,
              std::uint32_t target, const Payload &data);
    void rejectUnavailable(LineWork &work, bool permanent);
    bool unavailable(std::uint64_t address) const noexcept;
    void advanceAtomic(LineWork &work);
    void commitAtomic(LineWork &work);
    void atomicEvent(const char *phase, const Transaction &txn);
    cc::glob::AtomicReplay atomicReplay_;
    cc::glob::AtomicReservation atomicReservations_;
    cc::glob::AtomicLiveness atomicLiveness_;
    std::set<cc::glob::AtomicKey> atomicCancelled_;
    std::uint64_t llCommits_=0,scAttempts_=0,scSuccess_=0,writeCommits_=0,replays_=0;
    std::uint64_t revokeWrite_=0,revokePermission_=0,revokeOwner_=0,revokeExpiry_=0,lastState_=0;
    cc::glob::AtomicKey fairKey(const Request &r) const;
    void select(std::uint64_t address);
    std::unordered_map<std::uint64_t,std::uint64_t> atomicEpochs_;
    std::uint64_t atomicEventSeq_ = 0;
    std::uint64_t atomicTick_ = 0;

    FlatBitmapDirectory directory_;
    std::size_t queueDepth_;
    std::unordered_map<std::uint64_t, LineWork> work_;
    std::unordered_map<std::uint64_t, PendingWriteback> writebacks_;
    std::vector<std::uint8_t> unavailable_;
    std::deque<Action> actions_;
};

} // namespace cc::ha

#endif
