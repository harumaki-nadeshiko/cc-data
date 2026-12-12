"""Docker-only native reference runs. These do NOT demonstrate UBCC traffic."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time

ROOT = Path(__file__).resolve().parents[2]
assert Path('/.dockerenv').exists(), 'Docker required'
p = argparse.ArgumentParser()
p.add_argument('--nodes', type=int, choices=(1, 2), required=True)
p.add_argument('--workload', choices=('components', 'ycsb', 'tpcc'), required=True)
p.add_argument('--timeout', type=int, default=90)
a = p.parse_args()
out = ROOT / 'build/tigon' / ('native-%s-%dn-%d' % (a.workload, a.nodes, time.time_ns()))
out.mkdir(parents=True)
env = dict(os.environ, TIGON_DSM_FILE=str(out / 'dsm.bin'))
env.pop('TIGON_DSM_SIM', None)
children, logs, commands = [], [], []
timed_out = False
try:
    for n in range(a.nodes):
        if a.workload == 'components':
            cmd = [str(ROOT / 'build/tigon/components'), str(n), str(a.nodes)]
        else:
            cmd = [str(ROOT / ('build/tigon/bench_' + a.workload)),
                '--id=%d' % n, '--servers=' + ';'.join('127.0.0.1:%d' % (19260+i) for i in range(a.nodes)),
                '--protocol=TwoPLPasha', '--threads=1', '--partition_num=%d' % a.nodes,
                '--partitioner=hash', '--use_cxl_transport=true', '--use_output_thread=false',
                '--enable_migration_optimization=true', '--migration_policy=Clock', '--when_to_move_out=OnDemand',
                '--enable_phantom_detection=true', '--enable_scc=false', '--scc_mechanism=NoOP',
                '--hw_cc_budget=2097152', '--pre_migrate=None', '--time_to_run=1', '--time_to_warmup=0',
                '--cxl_trans_entry_struct_size=1024', '--cxl_trans_entry_num=64', '--logtostderr=1',
                '--log_path=' + str(out / ('wal%d' % n)), '--wal_group_commit_time=20000', '--persist_latency=0']
            if a.workload == 'ycsb':
                cmd += ['--keys=64', '--query=rmw', '--read_write_ratio=50', '--cross_ratio=%d' % (50 if a.nodes == 2 else 0)]
            else:
                cmd += ['--query=mixed', '--neworder_dist=%d' % (50 if a.nodes == 2 else 0),
                        '--payment_dist=%d' % (50 if a.nodes == 2 else 0)]
        commands.append(cmd)
        log = (out / ('node%d.log' % n)).open('w')
        logs.append(log)
        children.append(subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT))
    deadline = time.monotonic() + a.timeout
    while any(c.poll() is None for c in children) and time.monotonic() < deadline:
        if any(c.poll() not in (None, 0) for c in children):
            break
        time.sleep(.2)
    timed_out = any(c.poll() is None for c in children)
finally:
    with (out / 'processes-before.txt').open('w') as f:
        subprocess.run(['ps', '-eo', 'pid,args'], stdout=f, check=True)
    for c in children:
        if c.poll() is None:
            c.kill()
        c.wait()
    with (out / 'processes-after.txt').open('w') as f:
        subprocess.run(['ps', '-eo', 'pid,args'], stdout=f, check=True)
    for log in logs:
        log.close()
checks = {}
for n, c in enumerate(children):
    text = (out / ('node%d.log' % n)).read_text(errors='replace')
    entry = dict(exit_zero=c.returncode == 0, no_fatal='Check failed:' not in text)
    if a.workload == 'components':
        entry['exact_values'] = text.count('TIGON COMPONENT PASS node=%d nodes=%d ring=16 full=2 next_key_abort=1 next_key_commit=1 value=21 offset_bounds=1' % (n, a.nodes)) == 1
    else:
        commits = re.findall(r'\] commit: (\d+)', text)
        entry['commits_positive'] = bool(commits) and sum(map(int, commits)) > 0
        if a.nodes == 2:
            entry['remote_access_positive'] = any(int(v) > 0 for v in re.findall(r'remote_access: (\d+)', text))
        entry['coordinator_exit'] = 'Coordinator exits.' in text
        entry['wal_nonempty'] = (out / ('wal%d_group_commit.txt' % n)).exists() and (out / ('wal%d_group_commit.txt' % n)).stat().st_size > 0
        if a.workload == 'tpcc':
            entry['consistency_twice'] = text.count('TPC-C consistency check passed!') == 2
    checks[str(n)] = entry
receipt = dict(backend='native-MAP_SHARED-reference-NOT-UBCC', workload=a.workload, nodes=a.nodes,
    timed_out=timed_out, passed=not timed_out and all(all(v.values()) for v in checks.values()),
    commands=commands, checks=checks, exits=[c.returncode for c in children])
identity_files = [Path(commands[0][0]), ROOT/'build/tigon/overlay-manifest.json']
identity_files += [f for f in (ROOT/'apps/tigon').glob('*') if f.is_file()]
receipt['sha256'] = {str(f.relative_to(ROOT)): hashlib.sha256(f.read_bytes()).hexdigest() for f in identity_files}
(out / 'result.json').write_text(json.dumps(receipt, indent=2) + '\n')
# Sparse backing files are disposable; retain logs and actual WALs.
(out / 'dsm.bin').unlink(missing_ok=True)
print(json.dumps(receipt, indent=2), '\nEvidence:', out)
raise SystemExit(0 if receipt['passed'] else 1)
