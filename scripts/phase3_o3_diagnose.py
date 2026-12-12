#!/usr/bin/env python3
"""Docker-only, isolated server reproduction and unmodified ARM CLI gate."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time

ROOT = Path(__file__).resolve().parents[1]
assert Path('/.dockerenv').exists(), 'Docker required'
p = argparse.ArgumentParser()
p.add_argument('--tag', required=True)
p.add_argument('--cpu', default='o3')
p.add_argument('--cores', type=int, default=32)
p.add_argument('--caches', action='store_true')
p.add_argument('--wall', type=int, default=7200)
p.add_argument('--extra', action='append', default=[])
p.add_argument('--binary', default='apps/phase3/transparent/work/gem5/build/ARM/gem5.fast')
p.add_argument('--debug', action='store_true')
p.add_argument('--observe', action='store_true')
p.add_argument('--idle-wall', type=int, default=0,
               help='hold ready server for a measured host interval before SQL')
p.add_argument('--sql-repeats', type=int, default=0)
a = p.parse_args()
if a.observe:
    os.environ['P3_OBSERVE'] = '1'
out = ROOT / 'apps/phase3/transparent-evidence/o3-diagnose' / a.tag
out.mkdir(parents=True, exist_ok=False)
rootfs = ROOT / 'apps/phase3/transparent/mysql-rootfs'
base = '/tmp/p3-diag-' + a.tag
data = rootfs / (base.lstrip('/') + '-data')
assert not data.exists()
subprocess.run(['cp', '-a', str(rootfs / 'tmp/p3-opt-64-data'), str(data)], check=True)
# Freeze the executable for this run: an incremental link replaces its source.
source_binary = ROOT / a.binary
binary = out / 'gem5.fast'
shutil.copy2(source_binary, binary)
common = ['--no-defaults', '--user=root', '--innodb-use-native-aio=0',
          '--innodb-flush-method=fsync', '--innodb-buffer-pool-size=32M',
          '--innodb-log-buffer-size=1M', '--innodb-redo-log-capacity=64M',
          '--innodb-read-io-threads=1', '--innodb-write-io-threads=1',
          '--basedir=/usr', '--datadir='+base+'-data', '--skip-log-bin',
          '--skip-networking', '--mysqlx=0', '--socket='+base+'.sock',
          '--pid-file='+base+'.pid', '--log-error='+base+'.err'] + a.extra
def command(role, guest, args, cpu, cores):
    cmd = [str(binary), '--listener-mode=on', '-d', str(out / role)]
    if a.debug and role == 'server':
        cmd += ['--debug-flags=SyscallVerbose', '--debug-start=288000000000',
                '--debug-end=300000000000', '--debug-file=syscalls.log']
    return cmd + [str(ROOT / 'configs/phase3/transparent_se.py')] + (['--caches'] if a.caches and role=='server' else []) + [
        '--cpu', cpu, '--cores', str(cores), '--binary', str(rootfs / guest),
        '--rootfs', str(rootfs), '--cwd', '/', '--ticks', '120000000000000000'] + ['--arg='+x for x in args]
cmd = command('server', 'usr/sbin/mysqld', common, a.cpu, a.cores)
report = dict(parameters=vars(a), command=cmd, passed=False,
              binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest())
report['mysqld_sha256'] = hashlib.sha256((rootfs/'usr/sbin/mysqld').read_bytes()).hexdigest()
report['mysql_sha256'] = hashlib.sha256((rootfs/'usr/bin/mysql').read_bytes()).hexdigest()
(out / 'launch.json').write_text(json.dumps(report, indent=2))
start = time.monotonic()
log = (out / 'server.log').open('w')
server = subprocess.Popen(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT)
(out / 'server.pid').write_text(str(server.pid))
err = rootfs / (base.lstrip('/') + '.err')
sql = ('CREATE DATABASE p3diag; USE p3diag; '
       'CREATE TABLE t(id INT PRIMARY KEY,v VARCHAR(8)) ENGINE=InnoDB; '
       "INSERT INTO t VALUES(1,'a'),(2,'b'); SELECT * FROM t ORDER BY id; "
       "UPDATE t SET v='c' WHERE id=1; SELECT * FROM t ORDER BY id; ")
sql += "UPDATE t SET v='d' WHERE id=2; UPDATE t SET v='b' WHERE id=2; " * a.sql_repeats
def dump_stage(stage):
    stats = out/'server/stats.txt'
    previous = stats.stat().st_size if stats.exists() else 0
    server.send_signal(10)
    # Stats output is buffered; a live copy can lag the requested SIGUSR1.
    # Final stats.txt is authoritative for calculating measurement windows.
    deadline = time.monotonic()+3
    while time.monotonic()<deadline and server.poll() is None:
        if stats.exists() and stats.stat().st_size>previous:
            break
        time.sleep(.1)
    if stats.exists():
        shutil.copy2(stats, out/(stage+'-stats.txt'))
    report[stage+'_wall'] = time.monotonic()-start
    (out/'stages.json').write_text(json.dumps(report,indent=2)+'\n')
try:
    next_progress = time.monotonic()+120
    while server.poll() is None and time.monotonic()-start < a.wall:
        if time.monotonic() >= next_progress:
            server.send_signal(10)
            next_progress = time.monotonic()+120
        if err.exists() and 'ready for connections' in err.read_text():
            report['ready_wall'] = time.monotonic()-start
            report['ready_error'] = err.read_text()
            dump_stage('ready')
            if a.idle_wall:
                time.sleep(a.idle_wall)
            dump_stage('sql_start')
            clientcmd = command('client', 'usr/bin/mysql',
                ['--no-defaults', '--protocol=SOCKET', '--socket='+base+'.sock',
                 '--ssl-mode=DISABLED', '-uroot', '--batch', '-e', sql], 'atomic', 1)
            report['client_command'] = clientcmd
            with (out / 'client.log').open('w') as clog:
                c = subprocess.run(clientcmd, cwd=ROOT, stdout=clog,
                                   stderr=subprocess.STDOUT, timeout=a.wall)
            report['client_rc'] = c.returncode
            report['client_guest'] = (out / 'client/guest.log').read_text()
            dump_stage('sql_end')
            shutdowncmd = command('shutdown', 'usr/bin/mysql',
                ['--no-defaults', '--protocol=SOCKET', '--socket='+base+'.sock',
                 '--ssl-mode=DISABLED', '-uroot', '--batch', '-e', 'SHUTDOWN;'], 'atomic', 1)
            with (out/'shutdown.log').open('w') as slog:
                shutdown = subprocess.run(shutdowncmd, cwd=ROOT, stdout=slog,
                                          stderr=subprocess.STDOUT, timeout=a.wall)
            report['shutdown_rc'] = shutdown.returncode
            report['server_rc'] = server.wait(timeout=a.wall)
            report['passed'] = c.returncode == 0 and shutdown.returncode == 0 and server.returncode == 0 and all(
                s in report['client_guest'] for s in ['1\ta\n2\tb', '1\tc\n2\tb'])
            report['passed'] &= 'Shutdown complete' in err.read_text()
            break
        time.sleep(2)
    else:
        report['blocker'] = 'server exited or readiness wall budget exhausted'
except Exception as e:
    report['blocker'] = str(e)
finally:
    if server.poll() is None:
        # Exact child PID only; preserve final gem5 stats when SIGINT works.
        server.send_signal(2)
        try:
            server.wait(timeout=20)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait()
    log.close()
    report['wall'] = time.monotonic()-start
    report['server_rc'] = server.returncode
    if err.exists():
        shutil.copy2(err, out / 'mysql.err')
    text = (out / 'server.log').read_text()
    report['device_ops'] = text.count('[P3-DEVICE] ')
    report['fsync'] = len(re.findall(r'\[P3-DEVICE\].* op=fsync ', text))
    report['unexpected_denials'] = [line for line in text.splitlines()
        if ('P3-MANIFEST-DENY' in line or 'P3-ENOSYS' in line) and 'unknown syscall=439' not in line]
    report['passed'] &= not report['unexpected_denials']
    (out / 'result.json').write_text(json.dumps(report, indent=2)+'\n')
    print(json.dumps(report, indent=2), flush=True)
raise SystemExit(0 if report['passed'] else 1)
