# Candidate only: stale copyback clean-sharer preservation

Not applied to Phase-1/2 tree. No O3 changes. Applied/tested only in
`build/tigon/isolated/gem5`, binary SHA256
`f36c21a151c3f3c1f15d912caf88949a91d9d158e77bb7f47c506993bb75fb24`.
Source comparison against the P3 build snapshot finds only this SLICC file changed.

## Observed failure

`build/tigon/sim-1n-1794164766810169906` uses unchanged Phase-3 gem5 SHA
`1e875131c25809d954db6a930507d6c0eb11cf5811125bc2d109d910b2bf83e0`.
gdb stops **before** the assertion on CBWrData_I where responder remains a sharer:
PA `0x897b40`, responder Cache.5 (cpu0.l1d), receiver Cache.8 (cpu0.l2),
WriteBackFull, BUSY_BLKD, ownerExists=false, ownerIsExcl=false, sharers={Cache.5},
expected data={CBWrData_I,CBWrData_SC}, full data mask, received 1 complete message.
This is a private line, not DSM. See `.gdb.log` and `node0/trace.log`.

## Exact event chain (ticks)

- 8762539500 Cache.5 local eviction UD→BUSY.
- 8762543000 Cache.5 sends WriteBackFull, waits interruptibly.
- 8762545000 Cache.8 receives SnpSharedFwd for another cluster's ReadShared.
- 8762548000 Cache.8 queues the incoming WriteBackFull behind its snoop.
- 8762554000 Cache.5 takes SnpShared while copyback waits.
- 8762558000 Cache.5 sends SnpRespData_SC_PD, restores copyback hazard.
- 8762565000 Cache.8 completes snoop to SC_RSC, preserving Cache.5 clean sharer;
  queued WriteBackFull is now stale, sends CompDBIDRespStale.
- 8762574000 Cache.5 receives stale response. Existing Receive_ReqResp unconditionally
  clears dataValid, despite the just-established SC state.
- 8762577000 Cache.5 Send_WBData chooses I rather than SC.
- 8762583000 receiving CBWrData_I's completed data would violate the retained-sharer
  assertion at CHI-cache-actions.sm:2927; gdb stops before it executes.

## Invariant argument

The downstream's valid clean sharer must disappear by the SC copyback path, which
already removes it for WriteBackFull/WriteEvictFull. Encoding I is only legal if
the downstream has already removed that sharer. Keeping dataValid when and only
when a stale CompDBIDResp meets `valid && !unique && !dirty` produces SC through
the existing Send_WBData branch, preserves the existing receiving assertion and
removes the sharer through the existing SC branch. No stale dirty/unique payload
is made valid by this patch; both retain the previous invalidation behavior.
Other stale response types (including Comp_UC) also retain previous behavior.

This is a narrow candidate supported by the observed trace, **not** a proof for
all concurrent writeback generations. Validate in an isolated tree against this
trace and stale-invalid/stale-shared/stale-dirty alternatives before adoption.
It does not claim to fix the separate Invalid transition, DynInst limit, latch
stall, or exit/drain issue without additional evidence.

## Isolated causal validation

`sim-1n-1794167035666579281/node0/trace.log` re-exercises the same `0x897b40`
hazard, not just a non-racing successful run: SnpSharedFwd, queued WriteBackFull,
SC_RSC → WriteBackFull_Stale → SendCompDBIDRespStale at 8762415500, followed by
CBWrData_SC at 8762432500/8762433500 and receiver Final → SC. Receiver assertion
is unchanged. Extracted before/after traces are `build/tigon/chi-897b40-*.trace`.
This validates the identified stale-clean-shared bug; does not close the other
outstanding liveness/drain defects.
