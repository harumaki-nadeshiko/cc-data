# Project Agent Rules

## Process termination (mandatory)

- **NEVER use `pkill -f`, `pkill -f <script>`, `killall`, or `pgrep -f <script>` to stop processes.** `pkill -f` matches its own command line and its parent chain (including the agent tool invocation), so it kills itself and the command repeatedly fails.
- To stop processes: first enumerate explicitly with `ps -eo pid,args` (or `ps -eo pid,cmd`), pick the exact PIDs that must be killed, then kill them one by one with `kill -9 <pid> [<pid>...]`.
- After killing, verify with `ps -eo pid,args` that the targeted PIDs are gone.

## Simulation progress

- A growing `tick` only proves that some module/channel is still pumping; it does **NOT** prove protocol-level progress. Deadlock/livelock can occur with ticks still advancing.
- Protocol progress must be checked with consistency-state evidence: UBCC-STATE counters (`outstanding`, `pending_requesters`, `resident_waiters`, `tombstones`), per-round/operation counters, expected event counts, and the verifier's round/value checks — not just tick deltas.
