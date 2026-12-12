#!/usr/bin/env python3
"""Docker-only isolated incremental build: do not replace Phase-1/2 binaries."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "apps/phase3/transparent"
if not Path("/.dockerenv").exists():
    raise SystemExit("Docker required")
p = argparse.ArgumentParser()
p.add_argument("--jobs", type=int, default=16)
a = p.parse_args()
OUT.mkdir(exist_ok=True)
work = OUT / "work"
work.mkdir(exist_ok=True)
clone = work / "gem5"
if not (clone / "build/ARM").exists():
    shutil.copytree(ROOT / "gem5", clone, dirs_exist_ok=True, symlinks=True,
                    ignore=shutil.ignore_patterns("build", ".git", "__pycache__", "m5out", ".scons*", "shared_ipc", "results", "logs"))
    (work / "apps").symlink_to(ROOT / "apps", target_is_directory=True)
    # Ruby EP sources have relative project headers; preserve the project layout.
    for name in ("protocol", "framework", "modules", "thirdparty", "build"):
        (work / name).symlink_to(ROOT / name, target_is_directory=True)
    (clone / "build").mkdir()
    # Reflink copy-on-write preserves the old tree and avoids consuming 10GiB.
    subprocess.run(["cp", "-a", "--reflink=auto", str(ROOT / "gem5/build/ARM"), str(clone / "build/ARM")], check=True)
shutil.copy2(ROOT / "gem5/src/sim/syscall_desc.cc", clone / "src/sim/syscall_desc.cc")
shutil.copy2(ROOT / "gem5/src/sim/syscall_emul.cc", clone / "src/sim/syscall_emul.cc")
shutil.copy2(ROOT / "gem5/src/arch/arm/linux/se_workload.cc", clone / "src/arch/arm/linux/se_workload.cc")
shutil.copy2(ROOT / "gem5/src/sim/mem_state.hh", clone / "src/sim/mem_state.hh")
if not (work / "configs").exists():
    (work / "configs").symlink_to(ROOT / "configs", target_is_directory=True)
with (OUT / "build.log").open("w") as log:
    result = subprocess.run(["scons", "build/ARM/gem5.opt", "--ignore-style", "-j" + str(a.jobs)],
                            cwd=clone, stdout=log, stderr=subprocess.STDOUT)
if result.returncode:
    raise SystemExit("Build failed: " + str(OUT / "build.log"))
binary = OUT / "gem5.opt"
shutil.copy2(clone / "build/ARM/gem5.opt", binary)
def sha(path):
    with path.open("rb") as f:
        return hashlib.sha256(f.read()).hexdigest()
manifest = {str(p.relative_to(ROOT)): sha(p) for p in (
    binary, ROOT / "gem5/build/ARM/gem5.opt", ROOT / "build/ARM/gem5.opt",
    ROOT / "gem5/src/sim/syscall_desc.cc", ROOT / "apps/phase3/PersistentDevice.hh",
    ROOT / "apps/phase3/UnixSocket.hh")}
(OUT / "build-manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
print(json.dumps(manifest, indent=2))
