# P6 global drain decision

Scope: post-exit global drain, six O3 cores/node, five concurrent application
threads. Keep the P3/Phase-1/2 source and binaries intact. Apply the candidate
only to the existing P6 isolated CHI build; preserve that build's independently
documented stale-clean copyback fix.

| Option | Intrusion | Simulation cost | Correctness / failure mode | P7 reuse |
|---|---|---|---|---|
| A: O3 drain/exit lifecycle | Small local O3 lifecycle patch; existing stage predicates retained | No guest thread or additional event type; synchronous bookkeeping at drain/exit | Must close cold/halted frontend state and notify completion after the existing exit callback. Cannot equate empty activeThreads with empty pipeline. | Natural post-exit global drain; live ROI/checkpoint resume needs separate coverage. |
| B: C++ helper event | New event ownership, schedule/cancel/resume lifecycle plus access to O3 drain | At least one additional event per retry; must choose retry cadence | Rechecking cannot repair a cold frontend state that never advances with an empty activeThreads list. Calling wakeCPU can be a no-op when activityRec is active. Unbounded polling can livelock. | Reusable only after defining cancellation and checkpoint/CPU-switch ownership. |
| C: guest helper | Guest launch/wakeup/termination protocol plus simulation hook | One ThreadContext and guest instructions/wakeup | A helper runs on its own O3 core; it does not make CPU0/CPU5 tick. Helper exit can recreate the same last-thread problem. Six-core capacity is already constrained. | Consumes resources and changes workload topology. |
| D: control thread | Application lifetime and termination redesign | Spin: recurring instructions/cache traffic; block: no progress guarantee | Does not repair another core's terminal lifecycle. Blocking can reproduce missing ticks; spinning prevents quiet drain. | Pollutes ROI and needs exclusion/accounting. |
| E: EP-only exit | Small runner change | Low | Private/EP completion alone cannot satisfy global DrainManager completion. Reject under the requested acceptance gate. | Only a deliberately weaker exit contract, not checkpoint/switch readiness. |

Decision: A, subject to stage-level evidence and verification. B is not a
strictly less intrusive solution: it still needs a lifecycle hook for an empty
core and adds an event owner. Prefer calling the existing `tryDrain()` where
the existing exit event finishes changing the drained predicates. No weakening
of `isCpuDrained()`, ROB/LSQ/rename invariants, or forced DrainManager count.

Important distinction: `Commit::drain()` sets `drainPending`; `drainImminent`
only controls safe-boundary/interrupt behavior. `Commit::isDrained()` checks
micro-PC, ROB and interrupt, not these flags. A false `drainImminent` does not
prove that Commit is the remaining blocker.

Evidence: the read-only `drain_diag.gdb` enumerates the actual remaining
Drainables and their stage statuses. `--drain` writes `nodeN/drain.json` only
after `m5.drain()` returns and `DrainManager.isDrained()` is true. The runner
requires this in addition to its ordinary/EP/UBCC and guest business checks.
The runner's host deadline polling is not a guest sleep or a drain criterion.

## Exact hooks and evidence

`sim-1n-1794224800504327882/node0/trace.log` ends its CPU0 drain
checks at tick 4016908000 (Fetch/Decode/Rename/IEW not yet drained).
The existing `threadExitEvent` at that same tick has priority 64, after
`tickEvent` priority 50; it sets the frontend Idle and clears thread-local
communication state, but cancels the next tick at 4016908500. The read-only
snapshot then finds CPU0's instList/removeList/exitingThreads empty and no
scheduled tick. CPU5's tick event has **never been scheduled** (`when=0`),
instcount=0, but BAC and Fetch are Running. Its active startup activity also
makes `wakeCPU()` return without scheduling. Thus two different lifecycle
omissions explain the two outstanding Drainables; a blanket retry event is
unnecessary.

The candidate `o3_drain_lifecycle.patch` adds 19 lines only in
`src/cpu/o3/cpu.cc`:

1. `CPU::drain()`: for SE, a Halted context with `readLastActivate()==0`
   uses the already-existing BAC/Fetch `haltThread` methods. This is the
   never-activated context missing its terminal frontend lifecycle, not a
   suspended/live thread. BAC still asserts its FTQ is empty. The original
   `isCpuDrained()` and `drainSanityCheck()` then run unchanged. This is
   idempotent across the DrainManager verification pass. A subsequently
   activated context uses the existing activateThread path.
2. `CPU::exitThreads()`: after the original halt/erase loop, call existing
   `tryDrain()`. This reports completion only when the CPU is Draining and
   **all** original stage/list predicates pass. No counter manipulation,
   execution-queue clearing, or new event. It runs after the existing
   cleanup, at the event's natural completion point.

Cost terminology: zero extra **simulated** helper events, guest instructions
or contexts. The existing global drain still consumes real simulation ticks
to retire private memory work; synchronous C++ checks have nonzero host cost.
Do not describe measured drain latency or host overhead as literally zero.
`Drain` debug output is enabled for acceptance evidence, not performance ROI.

Concurrent P6 development was rebuilding `bench_*.elf` and changing packed
metadata at the start of this study. `drain_freeze.py` therefore privately
copies the generated source/platform headers and builds fixed ELF inputs in
`build/tigon/drain-study/`, restoring ordinary `atomic64` only for the packed
word there. Frozen source includes the other session's metadata reporting
calls (zero counters on this ordinary path); their printed `mode=token-cas`
label is not a description of the frozen packed word. Source and ELF hashes,
compiler commands are in `inputs.json`; use these fixed inputs for paired
before/after measurements, not the changing default ELF or historical timing.
