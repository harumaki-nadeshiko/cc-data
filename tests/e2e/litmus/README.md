# Phase1 AArch64 outcome contract

`outcomes.json` is a versioned **expected** exact whitelist, not a measured result.
`model.json` pins herdtools7 7.58 to commit
`1ca343e16a2038e406d1ac674e7e3a1b722b36c7`, including all CAT dependencies.
The model file's Git blob SHA-1 is
`b33c20a161cff5ce487df3b9192d006b75bdf909`; this is Git's
`sha1("blob " + length + NUL + contents)`, not a raw file SHA-1.
The exact assembly programs are under `programs/`; 64-bit X registers and
aligned Normal coherent locations are used throughout. `ar` always means
STLR/LDAR (RCsc), never LDAPR. LB has no address/data/control dependency.

No herd/model/tests were executed by the owner. Live verification is blocked
until `bash scripts/phase1_herd_gate.sh` has been executed **inside Docker
`ubcc-dev:ubuntu20.04`**. This official gate bootstraps the exact herd source and
executable. `verify_model.py` delegates to that one gate; it has no separate
model implementation. The gate enumerates every final read tuple and compares
the complete state set, not just the focus predicate. It writes
`build/m1/litmus/model-verification.json` only
after every full-domain program agrees. A mismatch blocks integration; changing
the table to accommodate simulator output is prohibited. Retain stdout/stderr,
program/CAT hashes and receipt with the run artifacts. No generated files are
written under this source directory. `PHASE1_HERD_RECEIPT` overrides the default
build-tree receipt location. Live checking invokes the official gate's read-only
artifact hash and raw-stdout validation, never a model/build subprocess.

The eight programs per TC use the same instruction pairs as the guest. The
ten configuration rows are split-ISH × all eight variants plus wide-ISH × the
two ish variants. Split-ISH maps both sockets of a node to one ISH domain and
all nodes to one OSH domain. Wide-ISH maps all nodes to one ISH domain.
`scope_reference.py` selects the precise focus cycle coverage from the role
map. Cross-node split-ISH ish permits the weak focus; wide-ISH ish, osh, sy and
RCsc ar forbid it. The stock CAT has no project domain map: its ish result is
only the **full-domain** result. Domain selection needs independent reference
checks and TC264's actual cut/target evidence.

The checker never requires an allowed weak result to occur. Positive injected
weak outcomes and negative forbidden/missing evidence fixtures are in
`test_memory_order_verify.py`. Unit fixtures explicitly opt out of the model
receipt gate; live callers default to requiring it.
