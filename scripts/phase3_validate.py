#!/usr/bin/env python3
"""Docker-only transparent syscall tests and unmodified mysqld launch."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import shutil

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "apps/phase3/transparent"
CONFIG = ROOT / "configs/phase3/transparent_se.py"
if not Path("/.dockerenv").exists():
    raise SystemExit("Docker required")
p = argparse.ArgumentParser()
p.add_argument("--mysql", action="store_true")
p.add_argument("--freeze", action="store_true")
a = p.parse_args()
OUT.mkdir(exist_ok=True)
# Retire the superseded mailbox evidence, binaries and bytecode together.
for legacy in (ROOT / "apps/phase3/evidence", ROOT / "apps/phase3/__pycache__"):
    if legacy.exists():
        shutil.rmtree(legacy)

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def simulate(name, binary, arguments, extra=(), timeout=180):
    directory = OUT / name
    directory.mkdir(exist_ok=True)
    command = [str(OUT / "gem5.opt"), "-d", str(directory), str(CONFIG), "--binary", str(binary)]
    command += list(map(str, extra))
    for item in arguments:
        command += ["--arg=" + str(item)]
    env = {k: v for k, v in os.environ.items() if not k.startswith(("P3_", "EP_", "M1_", "E2E_", "UBCC_"))}
    try:
        with (directory / "sim.log").open("w") as log:
            result = subprocess.run(command, cwd=ROOT, env=env, stdout=log,
                                    stderr=subprocess.STDOUT, timeout=timeout)
        code = result.returncode
    except subprocess.TimeoutExpired:
        code = "TIMEOUT"
    return dict(name=name, command=command, returncode=code,
                guest=(directory / "guest.log").read_text() if (directory / "guest.log").exists() else "",
                stderr=(directory / "guest.err").read_text() if (directory / "guest.err").exists() else "",
                log=str((directory / "sim.log").relative_to(ROOT)))

if a.mysql:
    # The one-shot traced acceptance supersedes the old init-only retry path.
    raise SystemExit(subprocess.call(["python3", str(ROOT / "scripts/phase3_mysql_chain.py")], cwd=ROOT))
    rootfs = OUT / "mysql-rootfs"
    binary = rootfs / "usr/sbin/mysqld"
    if not binary.exists():
        raise SystemExit("Extract ARM64 mysql:8.0 rootfs first")
    common = ["--no-defaults", "--user=root", "--innodb-use-native-aio=0", "--innodb-flush-method=fsync",
              "--innodb-buffer-pool-size=32M", "--innodb-log-buffer-size=1M", "--innodb-redo-log-capacity=8M",
              "--basedir=/usr", "--datadir=/var/lib/mysql", "--skip-log-bin", "--skip-networking",
              "--mysqlx=0", "--log-error=/tmp/phase3-mysql.err"]
    # Each attempt starts from a fresh local data directory; a failed prior
    # initialize must not turn the next attempt into a spurious EEXIST failure.
    datadir = rootfs / "var/lib/mysql"
    if datadir.exists():
        shutil.rmtree(datadir)
    datadir.mkdir(parents=True)
    (rootfs / "tmp").mkdir(exist_ok=True)
    (rootfs / "tmp/phase3-mysql.err").unlink(missing_ok=True)
    result = simulate("mysql-init", binary, common + ["--initialize-insecure"],
                      ["--rootfs", rootfs, "--cores", 8, "--ticks", 2000000000000], timeout=240)
    result["mysqld_sha256"] = sha(binary)
    result["native_aio"] = False
    error = rootfs / "tmp/phase3-mysql.err"
    result["mysql_error_log"] = error.read_text() if error.exists() else ""
    result["normal_read_write_passed"] = False
    result["gem5_sha256"] = sha(OUT / "gem5.opt")
    text = (ROOT / result["log"]).read_text()
    result["device_completions"] = text.count("[P3-DEVICE] ")
    result["fsync_completions"] = len(re.findall(r"\[P3-DEVICE\].* op=fsync ", text))
    result["fdatasync_completions"] = len(re.findall(r"\[P3-DEVICE\].* op=fdatasync ", text))
    result["denied_operations"] = sorted(set(re.findall(r"\[P3-ENOSYS\] (?:unimplemented )?op=([a-zA-Z0-9_]+)", text)))
    result["denial_evidence"] = [dict(line=i, text=line) for i, line in enumerate(text.splitlines(), 1) if "[P3-ENOSYS]" in line]
    result["initialization_passed"] = result["returncode"] == 0 and not result["denial_evidence"]
    result["sql_status"] = "NOT_RUN_INITIALIZATION_FAILED"
    result["sql_method"] = "none; no init-file or client execution after initialization failure"
    result["socket_operations"] = sorted(set(re.findall(r"\[P3-UNIX\] op=(\w+)", text)))
    (OUT / "mysql-results.json").write_text(json.dumps(result, indent=2) + "\n")
    evidence = ROOT / "apps/phase3/transparent-evidence"
    evidence.mkdir(exist_ok=True)
    shutil.copy2(OUT / "mysql-results.json", evidence / "mysql-results.json")
    shutil.copy2(ROOT / result["log"], evidence / "mysql-init.log")
    (evidence / "mysql-error.log").write_text(result["mysql_error_log"])
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["returncode"] == 0 else 1)

subprocess.run(["aarch64-linux-gnu-gcc", "-O2", "-static", "-Wall", "-Wextra", "-Werror",
                str(ROOT / "apps/phase3/io_probe.c"), "-o", str(OUT / "io_probe")], check=True)
results = []
regressions = []
for source in ("regression", "concurrent_probe", "unix_probe", "offset_probe", "compat_probe"):
    subprocess.run(["aarch64-linux-gnu-gcc", "-O2", "-static", "-pthread", "-Wall", "-Wextra", "-Werror",
                    str(ROOT / ("apps/phase3/" + source + ".c")), "-o", str(OUT / source)], check=True)
for tag, binary, options in (("old", ROOT / "gem5/build/ARM/gem5.opt", []),
                             ("new-off", OUT / "gem5.opt", ["--disable-device"]),
                             ("new-on", OUT / "gem5.opt", [])):
    directory = OUT / ("regression-" + tag)
    directory.mkdir(exist_ok=True)
    command = [str(binary), "-d", str(directory), str(CONFIG), "--binary", str(OUT / "regression")] + options
    if tag == "old": command += ["--disable-device"]
    with (directory / "sim.log").open("w") as log:
        code = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, timeout=120).returncode
    text = (directory / "guest.log").read_text()
    regressions.append(dict(name=tag, returncode=code, guest=text, passed=code == 0 and "PASS" in text))
concurrent = simulate("concurrent", OUT / "concurrent_probe", [OUT / "concurrent.data"], ["--cores", 8])
concurrent["passed"] = concurrent["returncode"] == 0 and "checksum=PASS" in concurrent["guest"]
events = []
for line in (ROOT / concurrent["log"]).read_text().splitlines():
    if line.startswith("[P3-DEVICE] "):
        events.append(dict(re.findall(r"(\w+)=(\S+)", line)))
last = 0
for event in events:
    if int(event["start"]) < last or int(event["complete"]) != int(event["deadline"]):
        raise AssertionError("FIFO completion/causality failure")
    last = int(event["complete"])
concurrent["queue_peak"] = max(int(e["peak"]) for e in events)
concurrent["passed"] &= concurrent["queue_peak"] > 1 and int(events[-1]["outstanding"]) == 0
unix = simulate("unix", OUT / "unix_probe", ["/tmp/p3-unix-" + str(os.getpid())], ["--cores", 4])
unix["passed"] = unix["returncode"] == 0 and "P3-UNIX-PROBE PASS" in unix["guest"]
offset = simulate("offset", OUT / "offset_probe", [OUT / "offset.data"])
offset["passed"] = offset["returncode"] == 0 and "P3-OFFSET PASS" in offset["guest"]
compat = simulate("compat", OUT / "compat_probe", [OUT / "compat.data"])
compat["passed"] = compat["returncode"] == 0 and "P3-COMPAT PASS" in compat["guest"]
for cpu in ("atomic", "timing", "o3"):
    for n in ((4096, 65536, 1048576) if cpu == "atomic" else (4096,)):
        name = "probe-%s-%d" % (cpu, n)
        row = simulate(name, OUT / "io_probe", [OUT / (name + ".data"), n], ["--cpu", cpu])
        match = re.search(r"P3-IO bytes=(\d+) elapsed_ns=(\d+) checksum=PASS metadata=PASS denied=PASS", row["guest"])
        expected = n / 380000000 * 1e9 + 100000
        row.update(expected_ns=expected, measured_ns=int(match[2]) if match else None)
        row["relative_error"] = abs(row["measured_ns"] / expected - 1) if match else None
        row["passed"] = row["returncode"] == 0 and bool(match) and row["relative_error"] <= .10
        log = (ROOT / row["log"]).read_text()
        row["device_completions"] = log.count("[P3-DEVICE] ")
        row["drained"] = bool(re.search(r"op=close .*outstanding=0", log))
        results.append(row)
# Same application executable, disabled hook reaches old stock fsync failure.
# This confirms the opt-in boundary without invoking any Phase-1/2 harness.
off = simulate("disabled-control", OUT / "io_probe", [OUT / "disabled.data", 4096], ["--disable-device"])
off_log = (ROOT / off["log"]).read_text()
off["passed"] = "[P3-DEVICE]" not in off_log and "fsync" in off_log and off["returncode"] != 0
report = dict(passed=all(r["passed"] and r["drained"] for r in results) and off["passed"]
              and all(r["passed"] for r in regressions) and concurrent["passed"] and unix["passed"] and offset["passed"] and compat["passed"],
              probes=results, disabled_control=off, regressions=regressions, concurrent=concurrent, unix=unix, offset=offset, compat=compat,
              gem5_sha256=sha(OUT / "gem5.opt"), guest_sha256=sha(OUT / "io_probe"),
              storage=dict(sector=512, bytes_per_second=380000000, flush_ps=100000000, queue_depth=64))
subprocess.run(["python3", str(ROOT / "scripts/phase3_buffer_diagnose.py")], cwd=ROOT, check=True,
               stdout=subprocess.PIPE, text=True)
report["buffer_regression"] = json.loads((ROOT / "apps/phase3/transparent-evidence/buffer-results.json").read_text())
report["passed"] &= report["buffer_regression"]["passed"]
subprocess.run(["python3", str(ROOT / "scripts/phase3_hwcap_probe.py")], cwd=ROOT, check=True,
               stdout=subprocess.PIPE, text=True)
report["hwcap_regression"] = json.loads((ROOT / "apps/phase3/transparent-evidence/hwcap-results.json").read_text())
report["passed"] &= report["hwcap_regression"]["passed"]
subprocess.run(["python3", str(ROOT / "scripts/phase3_ppoll_probe.py")], cwd=ROOT, check=True,
               stdout=subprocess.PIPE, text=True)
report["ppoll_regression"] = json.loads((ROOT / "apps/phase3/transparent-evidence/ppoll-results.json").read_text())
report["passed"] &= report["ppoll_regression"]["passed"]
sources = [ROOT / path for path in ("apps/phase3/PersistentDevice.hh", "apps/phase3/GuestBuffer.hh", "apps/phase3/buffer_probe.c", "scripts/phase3_buffer_diagnose.py", "scripts/phase3_mysql_buffer_observe.py", "gem5/src/sim/mem_state.hh", "apps/phase3/UnixSocket.hh", "apps/phase3/Compat.hh", "apps/phase3/Poll.hh", "configs/phase3/syscall_manifest.json", "apps/phase3/io_probe.c",
           "apps/phase3/unix_probe.c", "apps/phase3/offset_probe.c",
           "apps/phase3/compat_probe.c", "scripts/phase3_mysql_chain.py",
           "scripts/phase3_mysql_progress.py", "scripts/phase3_mysql_campaign_summary.py",
           "apps/phase3/hwcap_probe.c", "scripts/phase3_hwcap_probe.py",
           "apps/phase3/ppoll_probe.c", "scripts/phase3_ppoll_probe.py",
           "apps/phase3/concurrent_probe.c", "apps/phase3/regression.c", "configs/phase3/transparent_se.py",
           "scripts/phase3_build.py", "scripts/phase3_validate.py", "scripts/run_phase3.sh",
           "gem5/src/sim/syscall_desc.cc", "gem5/src/sim/syscall_emul.cc", "gem5/src/arch/arm/linux/se_workload.cc")]
report["source_sha256"] = {str(path.relative_to(ROOT)): sha(path) for path in sources}
frozen_path = ROOT / "configs/phase3/frozen.json"
if a.freeze and report["passed"]:
    frozen_path.write_text(json.dumps(dict(route="transparent-se-syscall", tick_hz=10**12,
        storage=report["storage"], max_relative_error=.10,
         gem5_sha256=report["gem5_sha256"], guest_sha256=report["guest_sha256"],
        se_release=report["hwcap_regression"]["tests"][1]["release"],
        mysql_init_profile=dict(init_wall_timeout_seconds=7200, innodb_redo_log_capacity="64M",
                                innodb_log_buffer_size="1M", cores=64, init_passed=True,
                                full_sql_chain_passed=False),
        source_sha256=report["source_sha256"]), indent=2) + "\n")
elif not a.freeze:
    frozen = json.loads(frozen_path.read_text())
    if frozen.get("route") != "transparent-se-syscall" or frozen["source_sha256"] != report["source_sha256"] or frozen["gem5_sha256"] != report["gem5_sha256"]:
        raise SystemExit("freeze mismatch; explicit --freeze required")
(OUT / "results.json").write_text(json.dumps(report, indent=2) + "\n")
evidence = ROOT / "apps/phase3/transparent-evidence"
evidence.mkdir(exist_ok=True)
shutil.copy2(OUT / "results.json", evidence / "results.json")
shutil.copy2(OUT / "build-manifest.json", evidence / "build-manifest.json")
for name in ("concurrent", "unix", "offset", "compat", "probe-atomic-4096", "probe-atomic-65536", "probe-atomic-1048576", "probe-timing-4096", "probe-o3-4096"):
    shutil.copy2(OUT / name / "sim.log", evidence / (name + ".log"))
print(json.dumps(report, indent=2))
raise SystemExit(0 if report["passed"] else 1)
