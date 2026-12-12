#!/usr/bin/env python3
"""Docker-only Linux ppoll compatibility regression, no syscall additions."""
import json,os,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/"apps/phase3/transparent";E=ROOT/"apps/phase3/transparent-evidence"
assert Path("/.dockerenv").exists()
binary=OUT/"ppoll_probe";directory=OUT/"ppoll-probe";directory.mkdir(exist_ok=True)
subprocess.run(["aarch64-linux-gnu-gcc","-O2","-static","-pthread","-Wall","-Wextra","-Werror",str(ROOT/"apps/phase3/ppoll_probe.c"),"-o",str(binary)],check=True)
command=[str(OUT/"gem5.opt"),"-d",str(directory),str(ROOT/"configs/phase3/transparent_se.py"),"--binary",str(binary),"--cores","4","--arg=/tmp/p3-ppoll-"+str(os.getpid())]
with (E/"ppoll-probe.log").open("w") as log:
 result=subprocess.run(command,cwd=ROOT,env=dict(os.environ,P3_POLL_VERBOSE="1"),stdout=log,stderr=subprocess.STDOUT,timeout=180)
guest=(directory/"guest.log").read_text() if (directory/"guest.log").exists() else ""
report=dict(passed=result.returncode==0 and "P3-PPOLL PASS" in guest,returncode=result.returncode,guest=guest,command=command)
(E/"ppoll-results.json").write_text(json.dumps(report,indent=2)+"\n")
print(json.dumps(report,indent=2));raise SystemExit(0 if report["passed"] else 1)
