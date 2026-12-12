#!/usr/bin/env python3
"""Bounded Docker-only two-boot Atomic SE campaign, retaining exact evidence."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import time
import traceback
from verify import verify

ROOT = Path(__file__).resolve().parents[2]

def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()

def main():
    assert Path('/.dockerenv').exists(), 'Docker-only'
    p = argparse.ArgumentParser()
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--timeout', type=int, default=1800)
    p.add_argument('--contexts', type=int, default=48)
    p.add_argument('--nodes', type=int, choices=(1, 2), default=1)
    p.add_argument('--observe', action='store_true')
    p.add_argument('--gem5', type=Path, default=ROOT / 'build/mysql_dsm/gem5-se-fixed.fast')
    args = p.parse_args()
    if not args.gem5.is_file():
        p.error('missing P5 gem5: run python3 apps/mysql_dsm/build_se_fixed.py inside Docker first')
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=False)
    rootfs = ROOT / 'apps/phase3/transparent/mysql-rootfs'
    seed = ROOT / 'build/mysql_dsm/1n-final/n0/data'
    for n in range(args.nodes):
        (out / f'n{n}').mkdir()
        shutil.copytree(seed, out / f'n{n}/data')
        shutil.copy2(rootfs / 'usr/sbin/mysqld', out / f'n{n}/mysqld')
    shutil.copy2(ROOT / 'apps/mysql_dsm/schema.sql', out / 'schema.sql')
    # TLS-free, statically linked connector for this local UNIX functional gate.
    # mysql_native_password is built in; no server binary/rootfs changes.
    (out / 'auth.sql').write_text("ALTER USER 'root'@'localhost' IDENTIFIED WITH mysql_native_password BY '';\n")
    gem5 = out / 'gem5.opt'
    shutil.copy2(args.gem5, gem5)
    binary = out / 'mysql_dsm.arm'
    shutil.copy2(ROOT / 'build/mysql_dsm/mysql_dsm.arm', binary)
    result = dict(passed=False, nodes=args.nodes, rootfs=str(rootfs), datadirs=[str(out / f'n{n}/data') for n in range(args.nodes)],
                  seed=str(seed), initialization='copy of cleanly shut down QEMU-initialized MySQL 8.0.46 data; workload/recovery in SE',
                  gem5_sha256=sha(gem5), arm_sha256=sha(binary),
                  mysqld_sha256=sha(rootfs / 'usr/sbin/mysqld'),
                  cpu='AtomicSimpleCPU', contexts=args.contexts, epoch=50901, stages=[])
    result['runtime_sha256'] = {
        str(path.relative_to(rootfs)): sha(path)
        for pattern in ('**/ld-linux-aarch64.so.1', '**/libc.so.6', '**/libstdc++.so.6',
                        '**/libgcc_s.so.1', '**/libpthread.so.0')
        for path in rootfs.glob(pattern) if path.is_file()
    }
    for file in ('se_config.py', 'se_workload.hh', 'main.cc', 'transport.hh', 'journal.hh', 'sql.hh'):
        shutil.copy2(ROOT / 'apps/mysql_dsm' / file, out / file)
    (out / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')
    child = None
    try:
        for stage in ('prepare', 'recover'):
            (out / 'stop').unlink(missing_ok=True)
            for f in out.glob('ready*'):
                f.unlink()
            sim = out / stage
            sim.mkdir()
            cmd = [str(gem5), '-d', str(sim), str(ROOT / 'apps/mysql_dsm/se_config.py'),
                   '--rootfs', str(rootfs), '--run-dir', str(out), '--binary', str(binary),
                   '--stage', stage, '--contexts', str(args.contexts), '--nodes', str(args.nodes)]
            started = time.monotonic()
            item = dict(stage=stage, command=cmd)
            result['stages'].append(item)
            (out / 'manifest.json').write_text(json.dumps(result, indent=2) + '\n')
            env = dict(os.environ)
            if args.observe:
                env['P3_OBSERVE'] = '1'
            with (sim / 'sim.log').open('w') as log:
                child = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT)
                (out / 'pid.json').write_text(json.dumps(dict(pid=child.pid, stage=stage)) + '\n')
                deadline = started + args.timeout
                while child.poll() is None:
                    for n in range(args.nodes):
                        err = out / f'n{n}/server-{stage}.err'
                        if err.exists():
                            error_text = err.read_text(errors='replace')
                            if 'ready for connections' in error_text:
                                item.setdefault('ready_wall_seconds', {}).setdefault(str(n), time.monotonic() - started)
                            elif 'Aborting' in error_text or "Can't start server" in error_text:
                                raise RuntimeError(f'mysqld startup failed: {err}')
                    guest_err = sim / 'p5.err'
                    if guest_err.exists() and any(s in guest_err.read_text(errors='replace')
                                                 for s in ('P5-SE terminate', 'FAIL:')):
                        raise RuntimeError(f'P5 guest failed: {guest_err}')
                    if time.monotonic() > deadline:
                        raise TimeoutError(f'wall timeout: {sim}')
                    time.sleep(1)
                rc = child.returncode
            item['returncode'] = rc
            item['wall_seconds'] = time.monotonic() - started
            text = (sim / 'sim.log').read_text(errors='replace')
            item['device_completions'] = text.count('[P3-DEVICE] ')
            item['fsync'] = len(re.findall(r'\[P3-DEVICE\].* op=fsync ', text))
            item['fdatasync'] = len(re.findall(r'\[P3-DEVICE\].* op=fdatasync ', text))
            item['exit'] = re.findall(r'P5-SE-EXIT[^\n]+', text)
            item['denials'] = [s for s in text.splitlines() if 'P3-MANIFEST-DENY' in s or 'P3-ENOSYS' in s]
            item['p5_output'] = (sim / 'p5.log').read_text(errors='replace') if (sim / 'p5.log').exists() else ''
            item['p5_error'] = (sim / 'p5.err').read_text(errors='replace') if (sim / 'p5.err').exists() else ''
            if rc or 'P5-SE COMPLETE' not in item['p5_output']:
                raise RuntimeError(f'{stage} failed: rc={rc}; inspect {sim}/sim.log and p5.err')
            for n in range(args.nodes):
                assert 'Shutdown complete' in (out / f'n{n}/server-{stage}.err').read_text()
            unexpected = [s for s in item['denials'] if 'unknown syscall=439' not in s]
            assert not unexpected, unexpected
        queries = {
            'SELECT id,balance,version FROM p5.accounts ORDER BY id': 'accounts',
            'SELECT xid,data_sql FROM p5.receipts': 'receipts',
            'SELECT xid FROM p5.aborts': 'aborts', 'XA RECOVER': 'xa-final'}
        def sql(n, q):
            return [line.split('\t') for line in (out / f'n{n}' / (queries[q] + '.tsv')).read_text().splitlines()]
        result['verification'] = verify(out, args.nodes, 50901, 5, sql)
        for n in range(args.nodes):
            assert (out / f'n{n}/xa-before-restart.tsv').read_text() == (out / f'n{n}/xa-after-restart.tsv').read_text()
        result['passed'] = True
    except Exception as e:
        result['error'] = str(e)
        result['traceback'] = traceback.format_exc()
    finally:
        if child and child.poll() is None:
            result['cleanup_ps_before'] = subprocess.check_output(['ps', '-eo', 'pid,args'], text=True)
            subprocess.run(['kill', '-9', str(child.pid)], check=True)
            child.wait()
            result['cleanup_ps_after'] = subprocess.check_output(['ps', '-eo', 'pid,args'], text=True)
        (out / 'result.json').write_text(json.dumps(result, indent=2) + '\n')
        print(json.dumps({k: v for k, v in result.items() if not k.startswith('cleanup_ps')}, indent=2), flush=True)
    return 0 if result['passed'] else 1

if __name__ == '__main__':
    raise SystemExit(main())
