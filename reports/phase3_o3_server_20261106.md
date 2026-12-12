# P3 SE O3 mysqld server diagnosis — completed functional gate

All builds, guest executions, native inspection utilities and perf attachments run
inside `ubcc-dev:ubuntu20.04`. No commits. Phase 1/2 harness is untouched.
Evidence root: `apps/phase3/transparent-evidence/o3-diagnose/`.

## Established findings

* The original wrapper in Docker container `phase3-o3-sql-32` searched for
  `ready for connections` in gem5's `server.log`. mysqld writes it into its
  separate `--log-error` file. The replacement P3-only runner checks that file.
* `[P3-SYSCALL-FIRST]` logs only first occurrence of each syscall **name**.
  Absence of new names is not absence of syscalls. The original log continues
  to print `mprotect` after its last storage operation.
* `prlimit` resource 7 is `RLIMIT_NOFILE`, not NPROC. `doClone()` returns EAGAIN
  when `System::threads.findFree()` has no spare context. O3 8-core server
  reproduces MySQL's `std::system_error: Resource temporarily unavailable`
  (baseline8, sim 0.206128 s, wall 888.91 s).
* O3 32-core `observe32` reproduces the storage plateau after operation 1715
  at tick 297264392790. It subsequently **leaves the plateau without a syscall,
  futex or pipeline semantic patch**, reaching >1780 storage operations.
* During the plateau, cpu1/pid101 remains Active and retires instructions in
  `dd::unescape`, related dictionary property parsing and allocation. The main
  thread is in `pthread_join`-style FUTEX_WAIT_BITSET on child TID 101; background
  workers wait on their condition variables. Seventeen clone calls succeed;
  unused contexts remain available. No socket poll is on the active path.
* `detail32` samples prove input-pointer progress inside a bounded string:
  at sim .3010039785, x19=0x3feed07118; at .3050039785,
  x19=0x3feed42151; both share base 0x3feed05640, length 0x3dafb.
  Later samples operate on different, shorter strings. This is useful work,
  not ut_delay, a fixed-PC pipeline stall, or a single endless string loop.
* `observe32` SIGUSR1 stats: sim .5652818105 s, host 2191.55 s,
  354563802 instructions, while last storage operation still reports .29726439279.
  Last storage tick is therefore an invalid estimator of current simulation time.

## Experiments and instrumentation

`scripts/phase3_o3_diagnose.py` clones only the initialized datadir, freezes an
executable per new run, launches server and unmodified ARM mysql CLI, records
correct SELECT output, then SHUTDOWN. Formal measurements separate readiness,
SQL start/end and shutdown; external AF_UNIX client clocks are not synchronized.

`apps/phase3/Observe.hh` is opt-in `P3_OBSERVE` instrumentation: thread status,
PC, committed instructions, last syscall/arguments and clone results. It is
off for formal32. No O3 source changes.

`configs/phase3/transparent_se.py --caches` is an opt-in classic coherent
32KiB 2-way L1 configuration (1-cycle tag/data/response), tested separately.
The original uncached configuration remains the default.

`small32` disables log-writer threads and performance_schema, sets purge/page
cleaner counts to 1, max_connections=4, thread_cache_size=0. It also reaches
the same dictionary plateau, then leaves it; these knobs do not remove the
underlying dictionary startup work.

Perf attach `observe32/stall-perf.data`: 23623 user-cycle samples over 120 wall
seconds. Self hotspots (rounded aggregate of perf report): CPU::tick 4.76%,
LSQUnit::read 4.71%, DynInst refcount deletion 4.27%, checkViolations 3.64%,
LSQRequest::mainReq 3.60%, shared_ptr release 3.36%, allocation 3.07%,
TimeBuffer advance 2.87%, IQ scheduling 2.58%, IEW tick 1.69%.
`phase3_perf_resolve.py` maps perf's deleted-ELF **file offsets** to ELF virtual
addresses using PT_LOAD, then resolves against the preserved exact binary.

## Invalid/limited diagnostic trials (not PASS)

* baseline32 remote guest GDB connect crashed the fast build. Inspection shows
  remote_gdb initializes its selected context inside an `assert`, unsafe with
  NDEBUG. This debugger-path issue is not the mysqld stall. Remote GDB is no
  longer used.
* baseline64 host GDB function-call sampling obtained a PC snapshot, but the
  run later segfaulted. Use it only as supporting evidence; independent
  periodic samplers and a fresh original-binary 64-core run provide validation.
* atomic64 reached ready but its client launch overlapped an incremental link
  which temporarily removed the executable path. It is not a functional PASS.
  The runner now freezes its executable. atomic64b repeated the test and passed:
  ready wall 664.67 s, total 750.36 s, sim 2.449811 s, 3034 device completions,
  408 fsync, correct SELECT rows before and after UPDATE, clean SHUTDOWN.

## Final conclusion

**The reproduced 1715/1716-operation plateau is a long CPU-bound dictionary
startup phase, not a deadlock.** O3 retires hundreds of millions of useful
instructions while storage is quiet. Default-parameter uncached O3-32 eventually
reaches ready and completes correct SQL and clean shutdown. No futex/syscall
semantic or O3 pipeline patch is required for this plateau. The operational fix
is correct readiness detection, live stats/PC-based progress, sufficient startup
wall budget, and optionally the explicitly modeled private L1 configuration.

This finding does not claim all SE waits are fully Linux-equivalent. It excludes
the proposed wait/pipeline causes **at this reproduced startup plateau**, using
changing string pointers, retired instructions, later device completions, and
end-to-end SQL, not tick deltas alone.

### Completed validation matrix

All successful rows use fresh copies of `tmp/p3-opt-64-data`, no `--initialize`.
Ready sim time is from MySQL's guest timestamp; total sim time is final gem5
stats. Wall is runner elapsed time, including launch overhead and client waits.

| Evidence | CPU / configuration | Ready sim s | Ready wall s | Total wall s | Device / fsync | Result |
|---|---|---:|---:|---:|---:|---|
| baseline8 | O3 8, uncached/default knobs | — | — | 888.91 | 721 / 16 | FAIL: thread contexts exhausted |
| observe32 | O3 32, uncached/default knobs | 1.448697 | 5821.96 | 6759.31 | 3102 / 440 | PASS, total sim 2.9486604195 s |
| small32 | O3 32, uncached/reduced knobs | 1.328303 | 5407.53 | 6139.77 | 2962 / 341 | PASS, total sim 2.3378881955 s |
| cache32 | O3 32, private L1/default knobs | 0.422035 | 2830.89 | 3316.45 | 3012 / 396 | PASS, includes 120 wall s idle |
| formal32 | O3 32, private L1/default knobs, observation off | 0.421497 | 2845.10 | 3792.24 | 4191 / 986 | PASS, 100 extra UPDATEs; total sim 170.364823386 s |
| atomic64b | Atomic 64/default knobs | 0.605941 | 664.67 | 750.36 | 3034 / 408 | PASS |
| original64 | O3 64, original SHA 5248a2ed… | not reached in bounded control | — | 3994.05 | 1839 / 40 | Partial control, deliberately stopped after leaving plateau |

The original64 control was stopped with exact PID SIGINT at sim
0.7574911815 s / 467250510 instructions. It proves the **unchanged original
binary** also leaves the plateau, but is not claimed as SQL PASS. detail32 was
also deliberately stopped after obtaining detailed parsing-progress evidence
(sim 1.3221038235 s, 2077 device operations). These two partial controls are
preserved as `passed:false`; full O3 gates are the four completed 32-core runs.
All task-created containers have exited; no simulations were left running.

### SQL evidence

Each PASS row executed the unmodified AArch64 `usr/bin/mysql`, with:

```sql
CREATE DATABASE p3diag;
USE p3diag;
CREATE TABLE t(id INT PRIMARY KEY,v VARCHAR(8)) ENGINE=InnoDB;
INSERT INTO t VALUES(1,'a'),(2,'b');
SELECT * FROM t ORDER BY id;
UPDATE t SET v='c' WHERE id=1;
SELECT * FROM t ORDER BY id;
SHUTDOWN;
```

Output is `1 a / 2 b`, then `1 c / 2 b`. formal32 additionally executed 50
pairs of `UPDATE ... v='d'` / `UPDATE ... v='b'` on id 2 and used a second
unmodified mysql CLI invocation for SHUTDOWN, keeping SQL and shutdown stats
separate. Client, shutdown client and server all returned zero. MySQL logs
`Shutdown complete`. Audit finds no unexpected manifest denials; syscall 439
is the existing handled faccessat2 probe.

Hashes:

* mysqld: `63ee9e2f51c1d52331b4ee8217969395f33fe676f17414c3d1ad2e9c49b901f5`
* mysql CLI: `6ff3a3dddfaa62a4577d8bd358c18f8856b574418addd64950ba63e397271e81`
* formal/cache simulator: `cb958d3861b7ac4a56d7d0f87ae2275828b7a2b3198052c6897340d4c984d039`
* observe/small simulator: `c52096c31e29683b70d9d9a3634a2a965a16e776975841a25c77d2bb58186256`

The latter binaries add opt-in diagnostics only; the formal run has them off.
The original gem5.opt was not replaced. The isolated work-tree gem5.fast was
rebuilt, and the exact original fast ELF is preserved at
`baseline64/gem5-original.fast`.

## Formal server performance (not datadir initialization)

Source: `formal32/server/stats.txt`, `formal32/server.log`, `formal32/result.json`,
`formal32/formal-perf.{data,txt}`, and generated `summary.json`.

Ready wall: **2845.10 s**. SQL phase wall: **540.55 s**. Whole server lifetime:
**3792.24 s wall**, **170.364823386 s sim**, **1,017,649,057 instructions**.
The large lifetime sim value includes idle waiting for independent client
instances and is **not** a valid sustained-workload throughput measurement.
Formal SQL-start to SQL-end stats contain 467 device completions and 228 fsync;
the interval includes ~10 s simulated client-start wait. Total 4191/986 includes
startup, background work, SQL and shutdown.

Two consecutive windows entirely inside the continuous UPDATE stream:

| Server tick interval | Sim s | Wall s | Instructions | Device | fsync | Wall / sim second |
|---|---:|---:|---:|---:|---:|---:|
| 166351802302500 → 166355814052000 | 0.0040117495 | 60.63 | 11,939,792 | 55 | 28 | 15,113.11 |
| 166355814052000 → 166359862054500 | 0.0040480025 | 60.64 | 11,968,271 | 53 | 26 | 14,980.23 |

A third shorter window is 0.002211519 sim s / 35.63 wall s, 31 device ops,
16 fsync (16,111.10 wall/sim). These are measured server-clock simulation costs,
not synchronized distributed-client latency or a full benchmark throughput score.
They demonstrate ongoing storage/SQL progress even with very small sim deltas.

SIGUSR1 writes are buffered: intermediate live snapshot copies can lag by one
dump. The table above is calculated from **final complete stats blocks**, not
the contemporaneous JSONL's potentially stale copied values.

### Formal perf

Attached after ready and SQL phase start, 120 wall seconds, **23,456** user-cycle
samples, zero lost samples. This window includes client startup/connection and
early SQL, not initialization. Hotspots: allocation 5.50%, deallocation 3.75%,
DynInst reference release 3.51%, Fetch 2.03%, CPU::tick 1.97%, IEW::tick 1.44%,
IQ scheduling 1.43%, cache tag lookup 1.43%, LSQ read 1.40%, commitInsts 1.31%.
There is no dominant host blocking futex/poll hotspot; the busy windows are
CPU-model work, not waiting on host storage.

### 30 s warmup + 30 s ROI estimate and feasibility

Using the two sustained UPDATE windows:

`60 × (14980.23 … 15113.11) = 898814 … 906786 wall seconds`

=> **249.67–251.89 hours, approximately 10.4–10.5 days per run**. Including
the shorter window gives a conservative upper planning value of **268.52 h
(11.2 days)**, plus ~47 min startup. A different query mix/core/cache model
requires a fresh short pilot; this is an extrapolation, not a completed 60 s ROI.

Idle server measured 155.231465 sim s in 120.31 wall s, with zero storage
completions. Its apparent ~46.5 wall-second cost for 60 simulated seconds is
**not applicable** to an active workload. Similarly the mixed SQL interval's
~0.9-hour extrapolation is contaminated by client-start idle time.

**Decision:** O3 functional SQL acceptance is feasible and passed. A continuous
30+30 s formal ROI is not practical for an interactive/hour-scale or multi-case
campaign on this single-process setup; it is technically runnable only with an
approximately eleven-day per-case budget. No 60 s sustained ROI PASS is claimed.

## Reproduction and follow-up

Recommended completed configuration, preserving modeled storage defaults:

```sh
docker run --rm --user 0:0 \
  -v "$PWD:$PWD" -v /tmp/opencode:/tmp/opencode -w "$PWD" \
  ubcc-dev:ubuntu20.04 python3 scripts/phase3_o3_diagnose.py \
  --tag o3-recheck-unique --cores 32 --caches --wall 7200 \
  --idle-wall 120 --sql-repeats 50
```

Use a new tag per invocation. Omit `--caches` to repeat the uncached control;
allow at least 7200 wall seconds for readiness on this machine. To complete the
remaining optional full 64-core control, use `--cores 64 --wall 14400 --binary
apps/phase3/transparent-evidence/o3-diagnose/baseline64/gem5-original.fast`.
The result must pass SELECT, clean shutdown and denial checks; readiness alone
is insufficient. `scripts/phase3_o3_results.py` regenerates the completed-run
audit and performance calculations inside Docker.
