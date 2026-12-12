# 8-transaction release and CHI hazard routing evidence

All runs use the frozen transport/RMW guests, Docker `ubcc-dev:ubuntu20.04`,
container cpuset **12-19** for the hazard runs below; the topology section at the end uses the expanded local **12-31**, and 8n1s heavy runs use the remote 512-core host. No Phase1/2/MySQL/drain/metadata sources changed.

## A: debug assertion versus release

`DynInst::instcount <= 1500` lives under `#ifndef NDEBUG`; standard gem5.fast
uses `NDEBUG, TRACING_ON=0`. No threshold or assert source edit was made.
Baseline fast SHA `a157780c...954c` ran the exact frozen 8tx cross100 ELF:
one run PASS, the next panicked on CHI `SnpRespData_I_PD / BUSY_INTR` at
`0x100009cc0c0`, tick 19209842500. Therefore release bypasses the debug guard,
but the workload was **not merely blocked by a debug assertion**.
The reason for the debug object's count growth has not been proven harmless;
failed gdb diagnosis (ENOSPC / externally SIGKILLed module processes) is not
instruction-unfolding evidence. No guest ISA/translation fault was observed in
the valid release failure; its stack is CHI dispatch, not ARM decode.

## B: proven wrong response ownership

`sim-2n-1794281875639890521/node1/trace.log` (now losslessly `.zst`) shows:

```
10752768500 addr=0x10000601540 incoming=SnpRespData_SC_PD
activeReq=SnpSharedFwd activeState=BUSY_BLKD activeExpectedSnp=1
targetReq=CleanUnique targetState=BUSY_INTR expectedSnp=0 expectedReq=0
```

The matching `.gdb.log` stops in doTransitionWorker on that response and confirms
the **demand** TBE was selected. Ports previously redirected *all* non-CompAck
responses and *all* data under `is_snp_tbe && is_req_hazard` to the suspended
demand. Snoop replies instead belong to the active snoop that issued them.

`chi_hazard_routing.patch` excludes all enumerated snoop response/data types
from this redirection. Actual demand replies still follow the existing late
buffer/re-drive path. CompAck handling and expected-response validation remain
unchanged. No transition is broadened, no reply is dropped, no directory bit is
forced and no assertion is deleted. The patch is applied **only** to
`build/tigon/isolated/gem5`, not the Phase1/2 protocol tree.

This differs from §9 stale-clean copyback: that bug encoded clean shared data as
I. Here the message encoding is valid but the wrong TBE receives it. Both fixes
are present in isolated regression builds; the old stale-clean-only fast failed.
The historical exact TPC-C `0x100100c0/SnpResp_I` did not recur with the newest
transport ELF; we do not fabricate a matching same-address trace. The generic
routing predicate applies to SnpResp_I too, but that historical instance remains
less directly evidenced than the captured SnpRespData_SC_PD case.

After patch, fast SHA `30edfded...cf13` passed three 8tx/node cross100 runs;
assert-enabled opt SHA `925a6be9...91c8a` passed bounded TPC-C2n. Ring counters,
nonzero RMW, WAL, global drain and order responsibilities are in
`build/tigon/stability-study/summary.json`. Repeats are bounded regression, not
a proof of unbounded liveness or full database recovery.

## Disk protection

`run_sim.py` defaults to **stream-summary**: no `EP_ORDER_EVIDENCE_ROOT`, no
`.oev.gz`; counters and Clear/ClearAck proof counts are extracted online.
Frozen simulator still emits full records to its pipe, so host processing is
not free, but the full stream is not persisted. Full persistence requires
`--evidence` or `EP_ORDER_EVIDENCE=1` (use for explicit retry/debug; no automatic
rerun or retroactive evidence claim). Cap defaults:

- child `RLIMIT_FSIZE=128MiB` per regular file (including debug/evidence/WAL);
- `RLIMIT_CORE=0`;
- retained console log ~16MiB per component plus bounded terminal tail;
- monitored aggregate run budget 512MiB, reserve 2GiB; exceeding stops NONPASS;
  aggregate polling can overshoot between checks, per-file kernel cap is hard;
- ENOSPC in pumps is recorded and the pipe continues draining; ps output failure
  cannot skip exact-child cleanup.

Newest summary-mode YCSB run is 43.3MB, TPC-C 42.0MB, no order files.
`sim-2n-1794285565098579331` remains unchanged and has an additional protected
receipt/guest/drain/state copy with SHA manifest. The interrupted TPC-C run
`sim-2n-1794286904986842941` has `interrupted.json`, not a fabricated result.

## Strict SnpResp expected-count/directory validation

`chi_snpresp_validation.patch` (isolated tree only) adds pre-count checks to
`Receive_SnpResp`/`Receive_SnpDataResp`: the reply must still be outstanding on
that TBE, the responder must be in `dir_sharers`, and owner/sharer role must
match the CHI response type; post-count `expected() >= 0` is asserted. Unknown
types error. Transitions, reply handling and directory updates are unchanged.

Coverage is machine-checked by `check_snpresp_coverage.py`: all 10
`CHIResponseType` `SnpResp*` and all 14 `CHIDataType` `SnpRespData*` values are
in the routing predicates (no missing/extra). `gem5-validate.fast` SHA
`25ceda15...faff` and `gem5-validate.opt` SHA `3090163b...cb78` include hazard
routing + stale-clean + validation.

Results (`build/tigon/hazard-validation/matrix.json`, report §13):

- 5/5 TPC-C 2n `validate.opt` runs PASS (10/15, 20/15, 10/30, 25/10, 15/20
  neworder/payment distributions), 1050.2–1219.4s; ring drained, WAL nonempty,
  consistency 2/2, drain once; runs #2/#3/#5 have nonzero RMW.
- 8tx cross100 YCSB `validate.fast` PASS, 2049.4s, RMW 1600/1397, WAL
  42,310/44,349B, ring 18/17 -> 0/0; strict assertions did not fire.
  Combined with the 3 prior hazard.fast 8tx PASS, that is 4 NDEBUG 8tx PASSes.
- `components` is the upstream component regression (MPSC ring, TwoPLPash
  latch, next-key B+Tree, offset bounds), not YCSB/TPC-C business. Default
  limits PASS in 35.1s; the earlier exit-1/no-fatal sample was the deliberate
  `--file-limit-mib 1 --evidence` test (`OSError: [Errno 27] File too large`),
  not a protocol failure.
- Historical `0x100100c0/SnpResp_I` used old ELF `9c7a0449...82cf2f`, absent
  from all 441 `*.elf` files now under `build` (`elf-scan.txt`). Same-class
  root cause is proven by the captured `SnpRespData_SC_PD` misroute; the exact
  address is explicitly recorded as not reproduced.

## Topology generalization: 2n2s and 8n1s

`run_sim.py --sockets 1|2` now drives `num_nodes*num_sockets` UBIO planes, full-mesh
topology and per-socket CHI/EP/UBAdapter generation; `sim_config.py` passes
`TIGON_DSM_SOCKETS` to the guest only when sockets>1. `platform.cc` maps every
(node,socket) plane (up to 32) and encodes the plane ordinal in packed DSM offsets;
the 1-socket encoding is unchanged. `components.elf` is linked with
`-Wl,--whole-archive -lpthread` and uses a 16MiB ELF PA base to avoid the rebuilt
layout aliasing; business guests keep the MemPool loader path.

Results (report §14; `build/tigon/topology-validation/`):

- 1n1s/2n1s component reruns PASS after the platform change (50.1s/68.2s).
- 2n2s: components PASS 76.3s; YCSB cross100 8tx/node PASS 6167.1s
  (4 planes, RMW 1089/1326, ring 18/17 -> 0/0, drain once); TPC-C 2n PASS
  1097.2s (RMW=0 in that sample). A first 3600s YCSB attempt timed out and is
  retained as NONPASS.
- 8n1s: components PASS locally in 367.3s (20-core cpuset under P5 contention)
  and remotely in 235.6s; TPC-C PASS remotely 2022.9s; YCSB cross100 8tx/node
  PASS remotely 4693.3s (8 planes, RMW 964-2971, ring 15-34 -> 0/0, WAL
  39-47KB/node, all UBCC responsibilities 0). The failed remote samples that
  used stale stable-copy ELFs (`f3b/10d1`) are retained as input-mismatch,
  not protocol failures.

Remaining gap: `cxlalloc_malloc` still homes business allocations on socket0;
socket1 DSM data placement is not stressed even though its CHI/EP/UBIO plane is
created and exercised by the topology/control path. This is not formal ROI/QPS.
