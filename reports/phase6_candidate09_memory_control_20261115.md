# Candidate09 campaign memory control correction

User reported OOM; Docker inspection confirmed `OOMKilled=true` for capture
containers `p6-cap-1794708770-3`, `p6-cap-1794710844-4`,
`p6-cap-1794711446-4`, `p6-cap-1794711597-8`.
Those helpers previously had `HostConfig.Memory=0`. This is an observation
infrastructure failure, not proof of a coherence protocol failure. The batch's
signal exits cannot be used as uncontaminated reproduction of the original18/17.
Kernel journal access was unavailable; attribution beyond these Docker records
is not established.

At correction time all eight campaign simulators and capture containers had
exited. Remote host: 944GiB total, approximately911GiB available. No unrelated
containers were changed.

Limits now applied to existing task containers:

|Component|Memory|Memory+swap|
|---|---:|---:|
|until-fail controller (stopped)|1GiB|1GiB|
|offline analysis|2GiB|2GiB|
|diagnostic watcher|512MiB|512MiB|

Updated launcher enforces 6GiB per simulation run, 2GiB per capture helper,
at most two active capture helpers, and a controller memory-limit precondition.
With eight runs and existing analysis/watcher, the sum of configured maximums
is55.5GiB (56GiB task budget). Docker's memory-swap equals memory, so swap does
not enlarge these budgets. Admission additionally requires batch budget plus
64GiB available host reserve. This controls this task's containers, not other
users' memory usage.

GDB no longer has unlimited max-value-size: maximum value16MiB, map traversal
4096 nodes/64 levels with cycle detection, vector size16384. Per-run usage and
Docker OOM status are recorded; OOM is classified RESOURCE_OOM_NOT_PROTOCOL.
Python syntax check passed inside Docker. Revised simulation/capture limits
have not yet been exercised in a new batch. No protocol edit or commit.
