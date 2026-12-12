#!/usr/bin/env python3
"""Docker-only differential test: identical binary with fault-in off/on."""
import json,os,re,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/"apps/phase3/transparent";E=ROOT/"apps/phase3/transparent-evidence"
assert Path("/.dockerenv").exists()
binary=OUT/"buffer_probe";source=OUT/"buffer-source.bin"
subprocess.run(["aarch64-linux-gnu-gcc","-O2","-static","-Wall","-Wextra","-Werror",str(ROOT/"apps/phase3/buffer_probe.c"),"-o",str(binary)],check=True)
source.write_bytes(bytes((i*17+11)&255 for i in range(1048576)))
rows=[]
for repair in (0,1):
 for kind in ("first","all","heap","file","invalid"):
  name="buffer-%s-fix%d"%(kind,repair);directory=OUT/name;directory.mkdir(exist_ok=True)
  command=[str(OUT/"gem5.opt"),"-d",str(directory),str(ROOT/"configs/phase3/transparent_se.py"),"--binary",str(binary)]
  for value in (kind,str(OUT/(name+".data")),str(source)):command.append("--arg="+value)
  env=dict(os.environ,P3_IO_VERBOSE="1",P3_IO_FAULT_IN=str(repair))
  with (E/(name+".log")).open("w") as log:result=subprocess.run(command,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,timeout=180)
  guest=(directory/"guest.log").read_text();match=re.search(r"result=(-?\d+) errno=(\d+)",guest)
  expected=1048576 if kind!="invalid" and (repair or kind=="all") else -1
  rows.append(dict(kind=kind,repair=repair,returncode=result.returncode,guest=guest,passed=result.returncode==0 and bool(match) and int(match[1])==expected and (expected<0 or "checksum=PASS" in guest)))
report=dict(passed=all(r["passed"] for r in rows),tests=rows)
(E/"buffer-results.json").write_text(json.dumps(report,indent=2)+"\n")
print(json.dumps(report,indent=2));raise SystemExit(0 if report["passed"] else 1)
