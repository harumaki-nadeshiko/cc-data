#!/usr/bin/env python3
"""One Docker-only ARM gem5 init -> server -> real Unix client SQL acceptance."""
import argparse,hashlib,json,os,re,shutil,subprocess,time
from pathlib import Path
from phase3_mysql_progress import Progress, wait_monitored
ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/"apps/phase3/transparent"
EVIDENCE=ROOT/"apps/phase3/transparent-evidence"
assert Path("/.dockerenv").exists()
parser=argparse.ArgumentParser()
parser.add_argument("--init-timeout",type=int,default=7200)
parser.add_argument("--redo-capacity",default="8M")
parser.add_argument("--log-buffer-size",default=None)
parser.add_argument("--cores",type=int,default=64)
parser.add_argument("--run-tag",default="timeout7200-redo8M-cores64")
parser.add_argument("--sample-interval",type=int,default=120)
parser.add_argument("--reuse-init",action="store_true",help="preserve the already initialized datadir; run only server/client")
options=parser.parse_args()
CAMPAIGN=EVIDENCE/"timeout-campaign"/options.run_tag
CAMPAIGN.mkdir(parents=True,exist_ok=False)
rootfs=OUT/"mysql-rootfs"
gem5=OUT/"gem5.opt"
config=ROOT/"configs/phase3/transparent_se.py"
sql="CREATE DATABASE p3; USE p3; CREATE TABLE t(id INT PRIMARY KEY,v VARCHAR(8)) ENGINE=InnoDB; INSERT INTO t VALUES(1,'a'),(2,'b'); SELECT * FROM t ORDER BY id; UPDATE t SET v='c' WHERE id=1; SELECT * FROM t ORDER BY id; SHUTDOWN;"
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def command(name,binary,args,cores):
 d=OUT/("chain-"+name);d.mkdir(exist_ok=True)
 # Two independent SE clocks communicate via host UNIX solely for functional
 # validation. Do not spend the client's 120 simulated seconds waiting for a
 # slower server clock, and do not use this cross-instance time as performance.
 ticks="1000000000000000000" if name=="client" else "120000000000000"
 return [str(gem5),"-d",str(d),str(config),"--binary",str(rootfs/binary),"--rootfs",str(rootfs),"--cwd","/","--cores",str(cores),"--ticks",ticks]+["--arg="+a for a in args]
def launch(name,cmd):
 (OUT/("chain-"+name)/"stats.txt").unlink(missing_ok=True)
 log=(OUT/("chain-"+name)/"sim.log").open("w")
 child=subprocess.Popen(cmd,cwd=ROOT,stdout=log,stderr=subprocess.STDOUT)
 return child,log
def record(name,cmd,rc):
 d=OUT/("chain-"+name);text=(d/"sim.log").read_text(errors="replace")
 all_denied=[dict(line=i,text=line) for i,line in enumerate(text.splitlines(),1) if "P3-MANIFEST-DENY" in line or "P3-ENOSYS" in line]
 expected=[r for r in all_denied if "unknown syscall=439" in r["text"]]
 denied=[r for r in all_denied if r not in expected]
 result=dict(returncode=rc,command=cmd,device_completions=text.count("[P3-DEVICE] "),
  fsync=len(re.findall(r"\[P3-DEVICE\].* op=fsync ",text)),fdatasync=len(re.findall(r"\[P3-DEVICE\].* op=fdatasync ",text)),denials=denied,expected_faccessat2_probes=expected,
 guest=(d/"guest.log").read_text(errors="replace") if (d/"guest.log").exists() else "",
 stderr=(d/"guest.err").read_text(errors="replace") if (d/"guest.err").exists() else "")
 shutil.copy2(d/"sim.log",EVIDENCE/("mysql-"+name+".log"))
 shutil.copy2(d/"sim.log",CAMPAIGN/("mysql-"+name+".log"))
 return result
EVIDENCE.mkdir(exist_ok=True)
data=rootfs/"var/lib/mysql"
if options.reuse_init:
 if not (data/"mysql.ibd").exists():raise SystemExit("--reuse-init requires initialized mysql.ibd")
else:
 if data.exists():shutil.rmtree(data)
 data.mkdir(parents=True)
for path in (("tmp/p3.sock","tmp/p3.pid","tmp/p3-server.err") if options.reuse_init else
             ("tmp/p3.sock","tmp/p3.pid","tmp/p3-init.err","tmp/p3-server.err")):(rootfs/path).unlink(missing_ok=True)
common=["--no-defaults","--user=root","--innodb-use-native-aio=0","--innodb-flush-method=fsync","--innodb-buffer-pool-size=32M","--innodb-log-buffer-size=1M","--innodb-redo-log-capacity="+options.redo_capacity,"--innodb-read-io-threads=1","--innodb-write-io-threads=1","--basedir=/usr","--datadir=/var/lib/mysql","--skip-log-bin","--skip-networking","--mysqlx=0","--socket=/tmp/p3.sock","--pid-file=/tmp/p3.pid"]
if options.log_buffer_size is not None:
 common=[a for a in common if not a.startswith("--innodb-log-buffer-size=")]+["--innodb-log-buffer-size="+options.log_buffer_size]
report=dict(passed=False,sql=sql,sql_method="unmodified ARM mysql CLI via host-backed AF_UNIX between two gem5 SE instances; functional gate, no cross-instance performance claim",gem5_sha256=sha(gem5),mysqld_sha256=sha(rootfs/"usr/sbin/mysqld"),client_sha256=sha(rootfs/"usr/bin/mysql"))
report["parameters"]=vars(options)
report["progress_evidence"]=str((CAMPAIGN/"progress.jsonl").relative_to(ROOT))
children=[]
try:
 if not options.reuse_init:
  cmd=command("init","usr/sbin/mysqld",common+["--initialize-insecure","--log-error=/tmp/p3-init.err"],options.cores)
  child,log=launch("init",cmd);children.append((child,log))
  progress=Progress(CAMPAIGN/"progress.jsonl",OUT/"chain-init",rootfs,"init")
  rc=wait_monitored(child,options.init_timeout,progress,options.sample_interval)
  log.close();report["init"]=record("init",cmd,rc)
  report["init"]["progress_final"]=progress.previous
  if rc!=0 or report["init"]["denials"]:raise RuntimeError("initialization failed or manifest denial; stop without expanding")
 else:report["init_reused"]=dict(source="timeout-campaign/timeout7200-redo64M-cores64/result.json",not_rerun=True)
 servercmd=command("server","usr/sbin/mysqld",common+["--log-error=/tmp/p3-server.err"],options.cores)
 server,log=launch("server",servercmd);children.append((server,log))
 deadline=time.monotonic()+1800
 def server_ready():
  error=rootfs/"tmp/p3-server.err"
  return (rootfs/"tmp/p3.sock").exists() and error.exists() and "ready for connections" in error.read_text(errors="replace")
 while not server_ready():
  if server.poll() is not None:raise RuntimeError("server exited before socket")
  if time.monotonic()>deadline:raise RuntimeError("server readiness timeout")
  time.sleep(.5)
 clientcmd=command("client","usr/bin/mysql",["--no-defaults","--protocol=SOCKET","--socket=/tmp/p3.sock","-uroot","--batch","-e",sql],1)
 client,clog=launch("client",clientcmd);children.append((client,clog))
 try:rc=client.wait(timeout=600)
 except subprocess.TimeoutExpired:client.kill();client.wait();rc="TIMEOUT"
 clog.close();report["client"]=record("client",clientcmd,rc)
 try:serverrc=server.wait(timeout=600)
 except subprocess.TimeoutExpired:server.kill();server.wait();serverrc="TIMEOUT"
 log.close();report["server"]=record("server",servercmd,serverrc)
 report["passed"]=rc==0 and serverrc==0 and "1\tc\n2\tb" in report["client"]["guest"] and not any(report[k]["denials"] for k in ("init","server","client") if k in report)
except Exception as error:report["blocker"]=str(error)
finally:
 for child,log in children:
  if child.poll() is None:child.kill();child.wait()
  if not log.closed:log.close()
 for name in (("server",) if options.reuse_init else ("init","server")):
  path=rootfs/("tmp/p3-"+name+".err")
  if path.exists():shutil.copy2(path,EVIDENCE/("mysql-"+name+"-error.log"));shutil.copy2(path,CAMPAIGN/("mysql-"+name+"-error.log"));report[name+"_error"]=path.read_text(errors="replace")
 (EVIDENCE/"mysql-chain.json").write_text(json.dumps(report,indent=2)+"\n")
 (CAMPAIGN/"result.json").write_text(json.dumps(report,indent=2)+"\n")
 print(json.dumps(report,indent=2))
raise SystemExit(0 if report["passed"] else 1)
