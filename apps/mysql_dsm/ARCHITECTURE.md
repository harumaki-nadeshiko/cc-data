# P5 split CHI / EP deployment

This is separate from the historical classic Atomic single-System gate.

## Reuse inventory

| Existing entry | Reused boundary | P5 adaptation |
|---|---|---|
| `tests/e2e/test_e2e.py:3951,4050-4140,4577-4653` | split CHI topology, local-node routing, protocol drain/exit pattern | no import of harness/test syscalls |
| `tests/e2e/run_multi.sh:92-105` | Port sync/link/DSM service knobs, network→UBIO→gem5 launch order | dedicated `run_chi.py`, isolated IPC and profile env |
| `configs/dsm_smoke.py` / `apps/dsm/run_smoke.py` | production Ruby/EP assembly, 2/8-node topology, verified P2 flags | new `chi_config.py`, MySQL processes/rootfs/P3 |
| `gem5/configs/ruby/CHI_ubcc_framework.py:161-574` | HNF, EP-SNF/RNF, UBAdapter, local DRAM, DSM mapping | process-local geometry override for 48 contexts; production source unchanged |
| `apps/dsm/platform.h`, `dsm.h` | se_segment, offset pointer, ARM LL/SC, ring publication | P5 `P5_CHI` transport backend, no P2 changes |
| `framework/Port.hh:20-40`, `UBAdapter.cc:2290-2334` | conservative PDES, minimum peer safeTs, common 1ps units | same clock domain contract; no host timestamp used as simulated latency |
| `apps/phase3/PersistentDevice.hh` | one persistent device FIFO per System | one System per gem5 process → independent per-node device |

## Process / address deployment

```text
networksim (complete topology, link delay 410000ps)
    ↕ Port timestamped IPC                    ↕
ubio(node0,socket0) [UBCC or ha-vi]        ubio(node1,socket0)
    ↕                                        ↕
gem5 node0: CHI HNF / EP / UBAdapter      gem5 node1: CHI HNF / EP / UBAdapter
  mysqld + P5 local agent/coordinator      mysqld + P5 local agent/coordinator
  local P3 device, datadir, UNIX socket    local P3 device, datadir, UNIX socket
```

Each node has an independent System and event queue. P5 has two agent workers and
two coordinator lanes per node in its own local guest process, while mysqld is a
second guest process. Local SQL uses the local UNIX socket only; remote work and
results go through P2 request/response rings. No remote SQL socket is opened.

Geometry is `DSM_SEGMENT_BYTES=2GiB`, one socket per node. Private allocation is
restricted to `[node<<40, (node<<40)+2GiB)`. Routing and metadata windows are never
SE allocation pools. Per-requester DSM PA is `(node<<40)+(2+home)*2GiB+offset`;
VA base is `2^48-(nodes+1)*2GiB`, exactly the P2 `se_segment` ABI. MySQL data stays
private; DSM planes contain only P5 metadata/queues/mailboxes. Each owner initializes
only its plane before waiting for remote ready. Config pins reduced MySQL
performance_schema=OFF to fit the existing 2GiB private-memory geometry.

Ruby/CHI is timing-only. P5 uses the existing O3-supported P2 LL/SC/fence route;
Atomic is not a substitute. These are bounded functional tests, not formal ROI/QPS.
48 contexts create 148 CHI controller IDs; a P5-local build must set
`NUMBER_BITS_PER_SET=256` (the preexisting binary uses64). No CPU pipeline change.

## Time and lifecycle

Port `syncInterval=linkLatency=2500ps`, one common tick origin per launch. Network
topology delay is410000ps; synchronization quantization is a known additional tail,
not measured queueing throughput. `chi_sync.hh` publishes stage counters per home;
node0 publishes a global future start_ns after all SQL/agents are ready. Each node
waits until that same simulated deadline. This is a functional window boundary,
not a performance ROI. Deadlines and sleeps use guest simulated clocks.

Prepare stage: every node runs5 transactions per lane; origin0 leaves an in-doubt
XA across nodes0/1; DSM stage barrier → queues empty → local SHUTDOWN. Each gem5
drains Sequencer/EP responsibility before a short observation-only interval to get
periodic home-state evidence, then `doExitCleanup` sends TERMINATE. UBIO exits
normally; networksim has no all-node service shutdown so the launcher ends its
recorded PID only after client/UBIO closure. A tick increase alone never yields PASS.

Recover stage: copy each successful prepare node's local datadir/journal into a
new run, start fresh UBIO/DSM, retain XID epoch51001, and compare XA RECOVER against
the prior snapshot. Apply presumed abort and C/A/partial-commit fixtures. The host
oracle merges only evidence files, not transaction data or live communication.

## Gates / limitations

1. Two-node request+response offset/LL-SC PoC, final NODE/ORDER/HOME/UBCC counters.
2. Two-node unmodified mysqld loader probe; separate from SQL gate.
3. Two-node prepare/recover + exact oracle, independent P3 fsync and local data.
4. Only after3 passes: eight-node small-data functional smoke.

`--profile ubcc|ha-vi` selects the production architecture profile. A profile option
is not evidence that HA passed; reports must list tested profiles. No formal ROI,
QPS, O3 pipeline modifications, P1/P2 harness changes, MySQL binary edits, or commits.
