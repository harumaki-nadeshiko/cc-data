#!/usr/bin/env python3
"""Read-only-artifact M1 scheduler; per-run exit codes, CPU/RAM bounds, no fail-fast."""
import argparse
import concurrent.futures
import itertools
import json
import os
import pathlib
import subprocess
import time


def expand(rounds, seeds):
    for arm, entry, seed, nodes, tc in itertools.product(
            ("ha-vi", "vanilla", "optimized"), ("lse", "llsc"), seeds,
            (2, 8), range(241, 249)):
        if tc == 247 and nodes == 2:
            continue
        yield dict(arm=arm, entry=entry, seed=seed, nodes=nodes, tc=tc,
                   llsc_mode="token" if entry == "llsc" or tc == 244 else "legacy",
                   contract="token-pair" if entry == "llsc" or tc == 244 else "legacy-exclusive",
                   rounds=rounds, threads=1, slots=17 if nodes == 8 else 5,
                   ram_gib=24 if nodes == 8 else 8)


def run(spec, artifacts, root):
    run_id = "m1_" + "_".join(str(spec[k]) for k in ("arm", "entry", "seed", "nodes", "tc"))
    env = dict(os.environ, E2E_RUN_ID=run_id, LOG_BASE=str(root / "logs" / run_id),
               M1_PREBUILT_DIR=artifacts, EP_SE_PRIMITIVES="1", M1_ENTRY=spec["entry"],
               M1_ROUNDS=str(spec["rounds"]), M1_SEED=str(spec["seed"]),
               M1_THREADS_PER_NODE=str(spec["threads"]), EP_DIRECT_FWD="0",
               EP_HA_PROFILE="ha-vi" if spec["arm"] == "ha-vi" else "ubcc",
               UBCC_BATCH_RS="0" if spec["arm"] == "vanilla" else "1",
               UBCC_POLICY="naive" if spec["arm"] == "vanilla" else "spill",
               EP_SILENT_UPGRADE="0" if spec["arm"] == "vanilla" else "1",
               M1_LLSC_MODE=spec["llsc_mode"], M1_CONTRACT=spec["contract"],
               M1_BARRIER_MASK_KIND="node")
    slopes = {241: .06, 242: .02, 243: .025, 244: .18, 245: .30, 246: .24, 247: .30, 248: .36}
    predicted = 40 + spec["rounds"] * slopes[spec["tc"]] * (4 if spec["nodes"] == 8 else 1)
    deadline = max(180, int(2 * predicted + 120))
    env["TIMEOUT_SEC"] = str(deadline)
    env["EP_PROTOCOL_WATCHDOG"] = "1"
    start = time.monotonic()
    log = root / "logs" / (run_id + "_runner.log")
    with log.open("w") as stream:
        try:
            proc = subprocess.run(["bash", "tests/e2e/run_multi.sh", f"--{spec['nodes']}n1s", str(spec["tc"])],
                                  cwd=root, env=env, stdout=stream, stderr=subprocess.STDOUT,
                                  timeout=deadline + 60)
            status = "PASS" if proc.returncode == 0 else "FAIL"
            code = proc.returncode
        except subprocess.TimeoutExpired:
            status, code = "TIMEOUT", 124
    return dict(spec, run_id=run_id, status=status, exit_code=code,
                elapsed=time.monotonic() - start, log=str(log))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--artifacts", required=True)
    p.add_argument("--rounds", type=int, default=1000)
    p.add_argument("--seeds", default="101")
    p.add_argument("--cpu-slots", type=int, default=30)
    p.add_argument("--ram-gib", type=int, default=48)
    p.add_argument("--execute", action="store_true")
    p.add_argument("--output", default="logs/m1_matrix.json")
    args = p.parse_args()
    root = pathlib.Path(__file__).resolve().parents[2]
    jobs = sorted(expand(args.rounds, [int(s) for s in args.seeds.split(",")]),
                  key=lambda s: (s["nodes"], s["tc"] in (245, 247, 248)), reverse=True)
    if not args.execute:
        print(json.dumps(jobs, indent=2))
        return
    results, active = [], {}
    with concurrent.futures.ThreadPoolExecutor() as pool:
        while jobs or active:
            used_cpu = sum(s["slots"] for s in active.values())
            used_ram = sum(s["ram_gib"] for s in active.values())
            for job in list(jobs):
                if job["slots"] + used_cpu <= args.cpu_slots and job["ram_gib"] + used_ram <= args.ram_gib:
                    active[pool.submit(run, job, args.artifacts, root)] = job
                    used_cpu += job["slots"]
                    used_ram += job["ram_gib"]
                    jobs.remove(job)
            if not active and jobs:
                raise SystemExit("insufficient CPU/RAM for smallest remaining run")
            done, _ = concurrent.futures.wait(active, return_when=concurrent.futures.FIRST_COMPLETED)
            for future in done:
                results.append(future.result())
                del active[future]
            (root / args.output).write_text(json.dumps(results, indent=2))
    raise SystemExit(any(r["status"] != "PASS" for r in results))


if __name__ == "__main__":
    main()
