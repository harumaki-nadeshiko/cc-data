#!/usr/bin/env python3
"""Read-only QEMU trace inventory + small reproducibility evidence, in Docker."""
import collections
import hashlib
import json
import re
import subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
assert Path("/.dockerenv").exists()
manifest=json.loads((ROOT/"configs/phase3/syscall_manifest.json").read_text())
names=set().union(*(set(manifest[k]) for k in ("allow","passthrough","implement","deny")))
pattern=re.compile(r"(?<![a-zA-Z0-9_])("+"|".join(sorted(names,key=len,reverse=True))+r")\(")
out=ROOT/"apps/phase3/transparent-evidence"
report={}
for name in ("trace.log","server-trace.log","client-trace.log"):
 path=Path("/tmp/opencode/mysql-trace")/name
 text=path.read_text(errors="replace")
 report[name]=dict(source=str(path),sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                  observed=dict(sorted(collections.Counter(pattern.findall(text)).items())))
report["note"]="Counts approximate due to multithreaded strace interleaving; syscall identities/trace SHA are provenance, not gem5 acceptance."
(out/"qemu-trace-audit.json").write_text(json.dumps(report,indent=2)+"\n")
lib=ROOT/"apps/phase3/transparent/mysql-rootfs/usr/lib64/libc.so.6"
text=subprocess.check_output(["aarch64-linux-gnu-objdump","-d","--disassemble=faccessat",str(lib)],text=True)
(out/"faccessat-disassembly.txt").write_text(text)
print(json.dumps({name:len(value["observed"]) for name,value in report.items() if isinstance(value,dict)}))
