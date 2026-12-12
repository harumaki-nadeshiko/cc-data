#!/usr/bin/env python3
"""Docker-only native DSM + unchanged ARM MySQL functional campaign (no performance claim)."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time
import traceback

from verify import verify

ROOT = Path(__file__).resolve().parents[2]
ROOTFS = ROOT / "apps/phase3/transparent/mysql-rootfs"
BIN = ROOT / "build/mysql_dsm/mysql_dsm"


def main():
    assert Path("/.dockerenv").exists(), "Docker-only"
    p = argparse.ArgumentParser()
    p.add_argument("--nodes", type=int, choices=(1, 2, 8), required=True)
    p.add_argument("--transactions-per-lane", type=int, default=20)
    p.add_argument("--interval-us", type=int, default=2000)
    p.add_argument("--out", type=Path, required=True)
    args = p.parse_args()
    assert args.transactions_per_lane >= 5 and args.interval_us >= 0
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    # Linux AF_UNIX has a 108-byte path limit.
    assert len(str(out / "n0/mysql.sock")) < 104
    epoch = time.time_ns() // 1000
    nodes = args.nodes
    commands, processes, logs = [], [], []
    servers, agents = [], []
    result = dict(passed=False, nodes=nodes, epoch=epoch, parameters=vars(args).copy(),
                  backend="native P2 mmap DSM queues + QEMU-user unchanged ARM MySQL",
                  clock="native monotonic functional arrivals; no unified simulator time; no QPS verdict",
                  rootfs=str(ROOTFS), rootfs_modified=False)
    result["parameters"]["out"] = str(out)

    def command(mode, node=0, *extra):
        return [str(BIN), mode, str(out), str(nodes), str(epoch), str(node), *map(str, extra)]

    def run(cmd, input=None, timeout=120):
        item = dict(command=cmd, input=input)
        commands.append(item)
        r = subprocess.run(cmd, input=input, text=True, capture_output=True, timeout=timeout, cwd=ROOT)
        item.update(returncode=r.returncode, stdout=r.stdout, stderr=r.stderr)
        if r.returncode:
            raise RuntimeError(json.dumps(item))
        return r.stdout

    def sql(n, query):
        text = run(command("sql", n), input=query)
        return [line.split("\t") for line in text.splitlines()]

    def launch(cmd, filename):
        commands.append(dict(command=cmd, log=filename))
        log = (out / filename).open("w")
        child = subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
        processes.append(child)
        logs.append(log)
        return child

    def wait(child, timeout=120):
        rc = child.wait(timeout=timeout)
        if rc:
            raise RuntimeError(f"child PID {child.pid} exit {rc}; inspect process logs")

    def common(n):
        d = out / f"n{n}"
        return ["qemu-aarch64-static", "-L", str(ROOTFS), str(ROOTFS / "usr/sbin/mysqld"),
                "--no-defaults", f"--basedir={ROOTFS / 'usr'}", f"--datadir={d / 'data'}",
                f"--socket={d / 'mysql.sock'}", f"--pid-file={d / 'mysql.pid'}",
                "--skip-networking", "--mysqlx=0", "--skip-log-bin",
                "--innodb-use-native-aio=0", "--innodb-flush-method=fsync",
                "--innodb-buffer-pool-size=32M", "--innodb-log-buffer-size=1M",
                "--innodb-redo-log-capacity=8M", "--innodb-read-io-threads=1",
                "--innodb-write-io-threads=1", "--innodb-flush-log-at-trx-commit=1",
                "--innodb-lock-wait-timeout=10", "--max-connections=32",
                *(["--user=root"] if os.getuid() == 0 else [])]

    def start_servers(suffix):
        group = []
        for n in range(nodes):
            err = out / f"n{n}/server-{suffix}.err"
            group.append(launch(common(n) + [f"--log-error={err}"], f"server{n}-{suffix}.log"))
        deadline = time.monotonic() + 180
        for n, child in enumerate(group):
            err = out / f"n{n}/server-{suffix}.err"
            while not (err.exists() and "ready for connections" in err.read_text(errors="replace")):
                if child.poll() is not None or time.monotonic() > deadline:
                    raise RuntimeError(f"server {n} readiness failure: {err}")
                time.sleep(.1)
        return group

    def start_agents(suffix):
        (out / "stop").unlink(missing_ok=True)
        for f in out.glob("ready*"):
            f.unlink()
        group = [launch(command("agent", n), f"agent{n}-{suffix}.log") for n in range(nodes)]
        deadline = time.monotonic() + 30
        while len(list(out.glob("ready*"))) != nodes * 2:
            if any(c.poll() is not None for c in group) or time.monotonic() > deadline:
                raise RuntimeError("agent readiness failure")
            time.sleep(.05)
        return group

    def stop_agents(group):
        (out / "stop").touch()
        for child in group:
            wait(child)

    try:
        result["mysqld_sha256"] = hashlib.sha256((ROOTFS / "usr/sbin/mysqld").read_bytes()).hexdigest()
        result["binary_sha256"] = hashlib.sha256(BIN.read_bytes()).hexdigest()
        result["version"] = run(["qemu-aarch64-static", "-L", str(ROOTFS),
                                 str(ROOTFS / "usr/sbin/mysqld"), "--no-defaults", "--version"])
        for n in range(nodes):
            (out / f"n{n}/data").mkdir(parents=True)
            run(common(n) + ["--initialize-insecure", f"--log-error={out / f'n{n}/init.err'}"], timeout=180)
        servers = start_servers("initial")
        for n in range(nodes):
            result.setdefault("settings", []).append(sql(n, "SELECT @@version,@@innodb_use_native_aio,@@innodb_flush_log_at_trx_commit,@@datadir"))
            run(command("load", n))
        run(command("init"))
        agents = start_agents("initial")
        drivers = [launch(command("run", n, args.transactions_per_lane, args.interval_us),
                          f"driver{n}.log") for n in range(nodes)]
        for child in drivers:
            wait(child, 180)
        recovery_evidence = []
        # Quiescent cut points; retained PREPARED branches, new coordinator process each time.
        for i, (point, decision) in enumerate((("prepared", "abort"), ("decision", "commit"),
                                                ("partial", "commit"), ("decision", "abort"))):
            tx = 900000000 + i
            run(command("inject", 0, tx, point, decision))
            before = [sql(n, "XA RECOVER") for n in range(nodes)]
            expected_prepared = (1 if nodes == 1 else 2) - (1 if point == "partial" else 0)
            assert sum(map(len, before)) == expected_prepared, (point, before)
            assert all(row[3] == f"p5_{epoch}_0_0_{tx}" for rows in before for row in rows)
            stop_agents(agents)
            if i == 0:
                # MySQL restart with unresolved XA exercises InnoDB durable prepared state.
                for n in range(nodes):
                    sql(n, "SHUTDOWN")
                for child in servers:
                    wait(child)
                servers = start_servers("restart")
                after_restart = [sql(n, "XA RECOVER") for n in range(nodes)]
                assert after_restart == before
            else:
                after_restart = None
            agents = start_agents(f"recovery{i}")
            for n in range(nodes):
                run(command("recover", n))
            # A repeated recovery must be a no-op, preserving one final decision.
            for n in range(nodes):
                run(command("recover", n))
            after = [sql(n, "XA RECOVER") for n in range(nodes)]
            assert not any(after)
            if decision == "abort":
                run(command("probe-aborted", 0, tx))
            recovery_evidence.append(dict(tx=tx, point=point, decision=decision,
                                          before=before, after_restart=after_restart, after=after))
        result["recovery"] = recovery_evidence
        result["verification"] = verify(out, nodes, epoch, args.transactions_per_lane, sql)
        result["queues"] = run(command("queues"))
        stop_agents(agents)
        for n in range(nodes):
            sql(n, "SHUTDOWN")
        for child in servers:
            wait(child)
        result["passed"] = True
    except Exception as e:
        result["error"] = str(e)
        result["traceback"] = traceback.format_exc()
    finally:
        alive = [c for c in processes if c.poll() is None]
        if alive:
            # Enumerate first, terminate only explicitly owned PIDs, then verify.
            result["cleanup_ps_before"] = subprocess.check_output(["ps", "-eo", "pid,args"], text=True)
            result["cleanup_pids"] = [c.pid for c in alive]
            for child in alive:
                subprocess.run(["kill", "-9", str(child.pid)], check=False)
                child.wait()
            result["cleanup_ps_after"] = subprocess.check_output(["ps", "-eo", "pid,args"], text=True)
        for log in logs:
            log.close()
        (out / "commands.json").write_text(json.dumps(commands, indent=2) + "\n")
        (out / "result.json").write_text(json.dumps(result, indent=2) + "\n")
        print(json.dumps({k: v for k, v in result.items() if not k.startswith("cleanup_ps")}, indent=2))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
