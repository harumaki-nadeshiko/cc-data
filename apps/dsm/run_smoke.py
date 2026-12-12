"""Docker-only standalone launcher for the Phase 2 DSM smoke matrix.

Every run is accepted only when all guest value checks pass and the EP order
responsibility counters drain to zero; a growing tick is never progress.
"""
import argparse
import gzip
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import threading
import time

ROOT = Path(__file__).resolve().parents[2]
assert Path("/.dockerenv").exists(), "Run in ubcc-dev:ubuntu20.04"

TOPOS = {"2n1s": (2, 1), "2n2s": (2, 2), "8n1s": (8, 1)}
p = argparse.ArgumentParser()
p.add_argument("--topology", choices=tuple(TOPOS), default=None)
p.add_argument("--num-nodes", type=int, choices=(2, 8), default=None)
p.add_argument("--num-sockets", type=int, choices=(1, 2), default=None)
p.add_argument("--bytes", type=int, choices=(128 << 20, 2 << 30), default=128 << 20)
p.add_argument("--domain", choices=("split-ISH", "wide-ISH"), default="wide-ISH")
p.add_argument("--queue-capacity", type=int, choices=(8, 64, 1024), default=64)
p.add_argument("--producers", type=int, choices=(1, 2, 4), default=1)
p.add_argument("--messages", type=int, default=100000,
               help="total queue messages (matrix uses 100000 or 1000000)")
p.add_argument("--barrier-rounds", type=int, default=25,
               help="application rounds (matrix uses 25 or 2000)")
p.add_argument("--timeout", type=int, default=900)
p.add_argument("--default-segment", action="store_true",
               help="128MiB compatibility run with DSM_SEGMENT_BYTES absent")
a = p.parse_args()

if a.topology:
    nodes, sockets = TOPOS[a.topology]
    if a.num_nodes is not None and a.num_nodes != nodes:
        p.error("--num-nodes conflicts with --topology")
    if a.num_sockets is not None and a.num_sockets != sockets:
        p.error("--num-sockets conflicts with --topology")
else:
    nodes = a.num_nodes if a.num_nodes is not None else 2
    sockets = a.num_sockets if a.num_sockets is not None else 1
    if (nodes, sockets) not in TOPOS.values():
        p.error("unsupported topology; use 2n1s, 2n2s, or 8n1s")
topology = next(k for k, v in TOPOS.items() if v == (nodes, sockets))
if a.messages < 1 or not 1 <= a.barrier_rounds <= 2000:
    p.error("--messages must be positive and --barrier-rounds in [1,2000]")
if a.default_segment and a.bytes != 128 << 20:
    p.error("--default-segment requires 128MiB")
if a.default_segment and a.topology not in (None, "2n1s"):
    p.error("--default-segment is only the 2n1s 128MiB compatibility run")

planes = nodes * sockets
# Keep the evidence directory short: IPC channel names are AF_UNIX paths.
tag = "%s-%d-%d" % (topology, a.bytes, time.time_ns())
out = ROOT / "build/dsm" / ("smoke-" + tag)
out.mkdir(parents=True)
ipc = out / "ipc"
ipc.mkdir()
order = out / "order"
order.mkdir()
# Do not inherit a Phase-1 fault injection or HA profile from the caller.
env = {k: v for k, v in os.environ.items()
       if not k.startswith(("EP_", "M1_", "E2E_", "UBCC_", "OURCC_", "DSM_"))}
env.update(DSM_SEGMENT_BYTES=str(a.bytes), UBCC_IPC_DIR=str(ipc),
           M1_SESSION_ID=str(time.time_ns()),
           EP_SE_PRIMITIVES="1", EP_OUTER_ORDER="1", EP_ORDER_DOMAIN=a.domain,
           M1_LLSC_MODE="token", EP_SILENT_UPGRADE="0", EP_DIRECT_FWD="0",
           EP_HA_PROFILE="ubcc", OURCC_CLEAR_PROFILE="ack",
           EP_ORDER_EVIDENCE_ROOT=str(order))
if a.default_segment:
    del env["DSM_SEGMENT_BYTES"]
(out / "environment.json").write_text(json.dumps(env, indent=2) + "\n")
topo = out / "topo.json"
topo.write_text(json.dumps(dict(
    num_nodes=nodes, num_sockets=sockets,
    links=[[i, 0, j, 0, 410000] for i in range(planes) for j in range(i + 1, planes)])))
children = []
pumps = []
KEEP_GEM5 = (b"[ORDER-STATE]", b"[NODE-STATE]", b"[ORDER-CPU-FENCE]",
             b"fatal:", b"panic:", b"Assertion", b"DSM SIM EXIT")
def pump(pipe, path, keep, cap):
    written = 0
    with path.open("wb") as f:
        for raw in iter(pipe.readline, b""):
            if keep is not None and not any(k in raw for k in keep):
                continue
            if written < cap:
                f.write(raw)
                written += len(raw)
    pipe.close()
def launch(name, cmd, keep=None, cap=64 << 20):
    child = subprocess.Popen(list(map(str, cmd)), cwd=ROOT, env=env,
                             stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT)
    thread = threading.Thread(target=pump, args=(
        child.stdout, out / (name + ".log"), keep, cap), daemon=True)
    thread.start()
    pumps.append(thread)
    children.append((name, child))
    return child

started = time.monotonic()
passed = False
checks = {}
node_pending = {}
try:
    launch("network", [ROOT / "build/bin/networksim", topo, str(nodes), str(sockets)])
    for node in range(nodes):
        for sock in range(sockets):
            launch("ubio-%d-%d" % (node, sock),
                   [ROOT / "build/bin/ubio", "--node=" + str(node),
                    "--socket=" + str(sock), "--num-nodes=" + str(nodes),
                    "--num-sockets=" + str(sockets), "--wait-bloom-ready=1"])
    guests = []
    for node in range(nodes):
        guests.append(launch("gem5-" + str(node), [ROOT / "build/ARM/gem5.opt",
            "--outdir=" + str(out / ("node" + str(node))), ROOT / "configs/dsm_smoke.py",
            "--node=" + str(node), "--binary=" + str(ROOT / "build/dsm/smoke.elf"),
            "--num-nodes=" + str(nodes), "--num-sockets=" + str(sockets),
            "--capacity=" + str(a.queue_capacity), "--producers=" + str(a.producers),
            "--messages=" + str(a.messages), "--rounds=" + str(a.barrier_rounds)],
            keep=KEEP_GEM5, cap=256 << 20))
    ubio_children = [c for n, c in children if n.startswith("ubio-")]
    deadline = time.monotonic() + a.timeout
    while any(g.poll() is None for g in guests) and time.monotonic() < deadline:
        if any(g.poll() not in (None, 0) for g in guests) or any(
                c.poll() is not None for c in ubio_children) or \
                children[0][1].poll() is not None:
            break
        time.sleep(1)
    # UBIOs drain and exit on their own once every guest is gone.
    drain_deadline = time.monotonic() + 30
    while any(c.poll() is None for c in ubio_children) and time.monotonic() < drain_deadline:
        time.sleep(1)
    passed = all(g.poll() == 0 for g in guests)
    passed = passed and all(c.poll() == 0 for c in ubio_children)
    def evidence_has(needles):
        found = {n: False for n in needles}
        for path in sorted(order.glob("order-node*.oev.gz")):
            with gzip.open(path, "rt", errors="replace") as fh:
                for line in fh:
                    for needle in needles:
                        if needle in line:
                            found[needle] = True
                    if all(found.values()):
                        return True
        return all(found.values())
    clear_proof = evidence_has(("kind=clear home=", "proof=ClearAck"))
    for node in range(nodes):
        guest = out / ("node" + str(node)) / "guest.log"
        text = guest.read_text() if guest.exists() else ""
        log = (out / ("gem5-" + str(node) + ".log")).read_text()
        err = out / ("node" + str(node)) / "guest.err"
        states = re.findall(r"\[ORDER-STATE\].*", log)
        drained = bool(states) and all(f"{key}=0" in states[-1] for key in (
            "ordinary_pending", "order_children", "pending_fences", "pending_clear",
            "pending_publication", "pending_release", "pending_order_ack", "store_queue_depth"))
        final_state = re.search(
            r"\[NODE-STATE\] controller=node node=%d final=1 .*pending=(\d+)" % node, log)
        node_final = bool(final_state)
        node_pending[str(node)] = int(final_state.group(1)) if final_state else -1
        memcpy = a.barrier_rounds * 16 if node == 0 else 0
        chunks = (a.messages + a.queue_capacity - 1) // a.queue_capacity
        barrier_waits = 2 * a.barrier_rounds + 2 * chunks + 3
        expected_pass = (
            "DSM SMOKE PASS node=%d bytes=%d nodes=%d sockets=%d capacity=%d "
            "producers=%d messages=%d rounds=%d count=%d writes=%d popped=%d "
            "rejected=%d barrier=%d memcpy=%d boundary=%d" % (
                node, a.bytes, nodes, sockets, a.queue_capacity, a.producers,
                a.messages, a.barrier_rounds, nodes * a.barrier_rounds,
                nodes * a.barrier_rounds, a.messages, 3 * planes,
                barrier_waits, memcpy, a.bytes - 16))
        expected_checks = (
            "DSM CHECKS node=%d rejected=%d memcpy_bytes=%d planes=%d last_byte_ok=1"
            % (node, 3 * planes, memcpy, planes))
        checks[str(node)] = dict(
            exit_ok=guests[node].poll() == 0,
            pass_line=text.splitlines().count(expected_pass) == 1,
            rounds=all(text.splitlines().count(
                "DSM VALUES node=%d round=%d count=%d writes=%d" % (
                    node, r, nodes * r, nodes * r)) == 1
                for r in range(1, a.barrier_rounds + 1)),
            boundary=any(expected_checks in line for line in text.splitlines()),
            no_guest_error=err.exists() and not err.read_text(),
            no_fatal=not re.search(r"fatal:|panic:|Assertion .* failed", log),
            order_drained=drained,
            node_final=node_final,
            parent_and_child=clear_proof,
            fence="[ORDER-CPU-FENCE] phase=RETURN" in log)
        passed = passed and all(checks[str(node)].values())
finally:
    # Enumerate before signalling only our recorded exact child PIDs.
    with (out / "processes-before.txt").open("w") as f:
        subprocess.run(["ps", "-eo", "pid,args"], stdout=f, check=True)
    for _, child in reversed(children):
        if child.poll() is None:
            child.terminate()
    for _, child in reversed(children):
        try:
            child.wait(timeout=15)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()
    with (out / "processes-after.txt").open("w") as f:
        subprocess.run(["ps", "-eo", "pid,args"], stdout=f, check=True)
    for thread in pumps:
        thread.join(timeout=30)
    elapsed = round(time.monotonic() - started, 3)
    hashes = {str(f.relative_to(ROOT)): hashlib.sha256(f.read_bytes()).hexdigest()
              for f in (ROOT / "build/ARM/gem5.opt", ROOT / "build/bin/ubio",
                        ROOT / "build/bin/networksim", ROOT / "build/dsm/smoke.elf")}
    sources = {str(f.relative_to(ROOT)): hashlib.sha256(f.read_bytes()).hexdigest()
               for f in sorted((ROOT / "apps/dsm").glob("*")) if f.is_file()}
    sources["configs/dsm_smoke.py"] = hashlib.sha256(
        (ROOT / "configs/dsm_smoke.py").read_bytes()).hexdigest()
    receipt = dict(passed=passed, topology=topology, num_nodes=nodes,
                   num_sockets=sockets, bytes=a.bytes, domain=a.domain,
                   queue_capacity=a.queue_capacity, producers=a.producers,
                   messages=a.messages, barrier_rounds=a.barrier_rounds,
                   default_segment=a.default_segment, elapsed_seconds=elapsed,
                   session=env["M1_SESSION_ID"], binaries=hashes, sources=sources,
                   checks=checks, node_pending=node_pending,
                   exits={name: child.returncode for name, child in children})
    (out / "result.json").write_text(json.dumps(receipt, indent=2) + "\n")
    print(json.dumps(receipt, indent=2), "\nEvidence:", out, flush=True)
raise SystemExit(0 if passed else 1)
