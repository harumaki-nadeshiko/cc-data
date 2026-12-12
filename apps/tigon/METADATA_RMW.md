# Default packed metadata token-CAS contract

`prepare.py` unconditionally replaces **only** the shared TwoPLPasha packed
`atomic_word` type with `tigon_dsm::metadata_atomic64`. Default `arm-bench` and
`latch-probe` require no experimental macro. The historical `P6_TOKEN_METADATA`
branch is gone. `P6_METADATA_STLR_BASELINE` exists only for an explicitly named
comparison target; neither business target defines it.

## Layout, correctness and completion

The word remains 8 bytes, 8-byte aligned. Offset/read count/write bit/latch bit/
next-key/CLOCK/SCC bits are unchanged. The upstream `TwoPLPashaMetadataShared`
internal latch serializes its read-modify-write sequences. Its constructor runs
before publication; subsequent setters execute under that latch. Therefore the
desired whole-word value computed by the upstream code is stable until unlock.

`metadata_atomic64::store(v)` is an **atomic replacement implemented by a CAS
loop**, not STLR: load expected, call Phase-2 token-aware CAS, retry comparison
failure. Successful lock acquisition, metadata mutation and latch release each
have a single successful STLXR/token-commit linearization point. No new per-row
private state, owner pointer, lock, sleep or cache flush is added.

Phase-2 `cas()` uses `dmb sy; ldaxr; compare; stlxr` (internal failed SC retries),
and native reference uses acquire/release compiler atomics. The pre-LL barrier
orders protected data before the release RMW; lock acquisition is acquire.
Release returns only after the RMW commits, so later polling cannot retroactively
cancel it as an ordinary write-upgrade. This is **coherent visibility**, not WAL
durability and not proof that every protocol queue is globally drained.
Finite progress still depends on the existing token arbiter and execution
environment; neither upstream CAS loops nor this adapter promise wait-freedom.

## Upstream correspondence (two distinct structures)

| Operation | BTree `OLTPRWSpinLatch` / `NodeLock` upstream | TwoPLPasha packed word adapter |
|---|---|---|
| Reader admission | CAS(reader count+1), iterator fetch_add | CAS latch acquisition; NO_WAIT check; token-CAS count update; token-CAS latch release |
| Writer admission | CAS(0 readers, writer id) | CAS latch; NO_WAIT reader/writer checks; token-CAS write bit; token-CAS release |
| Reader→writer upgrade | `tryUpgradeToWriteLock`: exactly one reader, CAS to writer; optimistic `upgradeToWriteLockOrRestart`: version CAS | No new upgrade API invented. Existing helper's state transitions remain serialized; any packed write uses token-CAS. BTree upgrade already uses the Phase-2 CAS adapter |
| Read unlock | CAS(count-1), iterator fetch_sub | CAS latch; token-CAS count-1; token-CAS latch release |
| Write unlock/downgrade | CAS(writer→0/reader), optimistic version fetch_add | CAS latch; token-CAS clear writer; protected tid/data writes; token-CAS latch release |
| Poll/check | atomic load, version check | LDAR; no RMW while a latch is observed held |

Upstream **packed** `TwoPLPashaMetadataShared` does use store under its internal
latch; it is not the same class as BTree's RMW latch. The adaptation borrows the
RMW linearization principle without changing either class's bit encoding or
transaction NO_WAIT behavior. Ordinary private data writes and protected shared
payload writes remain ordinary loads/stores; they are ordered by latch release.
Root publication, queues and epoch words retain their existing independent
protocols and are not reclassified as packed metadata by this change.

## Counters and tests

`P6 METADATA` prints per-thread API load/store-request/CAS/comparison-failure/
successful-RMW counts. `stores` counts requests implemented as CAS, not emitted
STLR instructions. CAS `failures` excludes the Phase-2 assembly's internal SC
retry loop. Periodic UBCC `sc_attempts/sc_fail_*` are separate sampled evidence.
Coordinator and worker reports are separate and must not be treated as a process
total if other threads use the word.

`metadata-test` runs the real packed API with 4 native threads/2000 protected
updates, checks failed CAS, final offset preservation and bit/count clearing.
`latch-probe` checks 3 concurrent two-node acquire/release rounds plus next-key,
values and queue flow. `latch-stlr-baseline` is a separate diagnostic ELF which
reproduces the release starvation; it does not overwrite default business ELFs.

Results, failures, wall/sim/WAL/queue/order evidence and exact commands are in
`build/tigon/rmw-validation/summary.json` and report §11. In particular, forced
remote YCSB completed metadata work but exposed a control-message cleanup wait;
the RMW task does not claim whole-system liveness is fully closed.
