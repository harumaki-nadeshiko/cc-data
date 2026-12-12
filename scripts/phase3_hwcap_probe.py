#!/usr/bin/env python3
"""Docker-only guest-observed default versus P3 HWCAP/ID feature gate."""
import json
import configparser
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "apps/phase3/transparent"
E = ROOT / "apps/phase3/transparent-evidence"
assert Path("/.dockerenv").exists()
subprocess.run(["aarch64-linux-gnu-gcc", "-O2", "-static", "-Wall", "-Wextra", "-Werror",
                str(ROOT / "apps/phase3/hwcap_probe.c"), "-o", str(OUT / "hwcap_probe")], check=True)
results = []
for name, expected, options in (("default", 1, ["--default-se-release"]), ("no-pmull", 0, [])):
    directory = OUT / ("hwcap-" + name)
    directory.mkdir(exist_ok=True)
    command = [str(OUT / "gem5.opt"), "-d", str(directory), str(ROOT / "configs/phase3/transparent_se.py"),
               "--binary", str(OUT / "hwcap_probe"), "--arg", str(expected), "--capture-id-checkpoint"] + options
    with (E / ("hwcap-" + name + ".log")).open("w") as log:
        result = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT, timeout=120)
    guest = (directory / "guest.log").read_text() if (directory / "guest.log").exists() else ""
    checkpoint = configparser.ConfigParser()
    checkpoint.read(str(directory / "id-checkpoint/m5.cpt"))
    ids = {section: checkpoint[section]["id_aa64isar0_el1"] for section in checkpoint.sections()
           if "id_aa64isar0_el1" in checkpoint[section]}
    decoded = {key: (int(value, 0) >> 4) & 15 for key, value in ids.items()}
    results.append(dict(policy=name, returncode=result.returncode, guest=guest,
                        release=json.loads((directory / "release.json").read_text()),
                        isa_id_registers=ids, id_aes_fields=decoded,
                        passed=result.returncode == 0 and "P3-HWCAP PASS" in guest and bool(decoded)
                        and all(value == (2 if expected else 1) for value in decoded.values())))
report = dict(passed=all(row["passed"] for row in results), tests=results)
(E / "hwcap-results.json").write_text(json.dumps(report, indent=2) + "\n")
print(json.dumps(report, indent=2))
raise SystemExit(0 if report["passed"] else 1)
