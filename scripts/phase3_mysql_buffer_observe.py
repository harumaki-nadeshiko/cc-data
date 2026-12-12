#!/usr/bin/env python3
"""Init-only diagnostic with repair OFF; not a server/client acceptance retry."""
import json,os,re,shutil,subprocess
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/"apps/phase3/transparent";E=ROOT/"apps/phase3/transparent-evidence"
assert Path("/.dockerenv").exists()
root=OUT/"mysql-rootfs";data=root/"var/lib/mysql-buffer-observe"
if data.exists():shutil.rmtree(data)
data.mkdir(parents=True)
(root/"tmp/p3-buffer-observe.err").unlink(missing_ok=True)
directory=OUT/"mysql-buffer-observe";directory.mkdir(exist_ok=True)
args=["--no-defaults","--user=root","--initialize-insecure","--innodb-use-native-aio=0","--innodb-flush-method=fsync","--innodb-buffer-pool-size=32M","--innodb-redo-log-capacity=8M","--innodb-read-io-threads=1","--innodb-write-io-threads=1","--basedir=/usr","--datadir=/var/lib/mysql-buffer-observe","--skip-log-bin","--skip-networking","--mysqlx=0","--log-error=/tmp/p3-buffer-observe.err"]
cmd=[str(OUT/"gem5.opt"),"-d",str(directory),str(ROOT/"configs/phase3/transparent_se.py"),"--binary",str(root/"usr/sbin/mysqld"),"--rootfs",str(root),"--cores","64","--cwd","/"]+["--arg="+a for a in args]
with (E/"mysql-buffer-observe.log").open("w") as log:
 result=subprocess.run(cmd,cwd=ROOT,env=dict(os.environ,P3_IO_VERBOSE="1",P3_IO_FAULT_IN="0"),stdout=log,stderr=subprocess.STDOUT,timeout=300)
text=(E/"mysql-buffer-observe.log").read_text()
error=root/"tmp/p3-buffer-observe.err"
if error.exists():shutil.copy2(error,E/"mysql-buffer-observe-error.log")
report=dict(returncode=result.returncode,command=cmd,diagnostic_lines=[dict(line=i,text=l) for i,l in enumerate(text.splitlines(),1) if "P3-IO-" in l])
(E/"mysql-buffer-observe.json").write_text(json.dumps(report,indent=2)+"\n")
print(json.dumps(report,indent=2))
