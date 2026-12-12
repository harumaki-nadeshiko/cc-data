"""P5 one-System Atomic SE: real mysqld + P5 guest, P3 I/O, reserved P2 plane."""
import argparse
import json
import os
from pathlib import Path
import m5
from m5.objects import (System, SrcClockDomain, VoltageDomain, ArmAtomicSimpleCPU,
                        SystemXBar, AddrRange, SimpleMemory, Process, SEWorkload,
                        Root, RedirectPath)
from m5.objects.ArmISA import ArmDefaultSERelease

p = argparse.ArgumentParser()
p.add_argument('--rootfs', required=True)
p.add_argument('--run-dir', required=True)
p.add_argument('--binary', required=True)
p.add_argument('--stage', choices=('prepare', 'recover'), required=True)
p.add_argument('--epoch', type=int, default=50901)
p.add_argument('--contexts', type=int, default=48)
p.add_argument('--nodes', type=int, choices=(1, 2), default=1)
p.add_argument('--ticks', type=int, default=30_000_000_000_000)
args = p.parse_args()
rootfs, run = Path(args.rootfs).resolve(), Path(args.run_dir).resolve()
repo = Path(__file__).resolve().parents[2]
out = Path(m5.options.outdir).resolve()
from _m5 import loader
loader.setInterpDir(str(rootfs))
os.environ['P3_GUEST_ROOT'] = str(rootfs)
os.environ['P3_PERSISTENT_DEVICE'] = '1'
manifest = json.loads((repo / 'configs/phase3/syscall_manifest.json').read_text())
allow = [name for group in ('allow', 'passthrough', 'implement') for name in manifest[group]]
(out / 'syscalls.allow').write_text('\n'.join(sorted(allow)) + '\n')
os.environ['P3_SYSCALL_ALLOW'] = str(out / 'syscalls.allow')

class Release(ArmDefaultSERelease):
    extensions = [str(x) for x in ArmDefaultSERelease().extensions if str(x) != 'FEAT_PMULL']

memory_bytes = args.nodes * (4 << 30)
system = System(mem_mode='atomic', mem_ranges=[AddrRange(0, size=memory_bytes)])
system.clk_domain = SrcClockDomain(clock='2GHz', voltage_domain=VoltageDomain())
system.cpu = [ArmAtomicSimpleCPU(cpu_id=i) for i in range(args.contexts)]
system.membus = SystemXBar()
system.memory = SimpleMemory(range=system.mem_ranges[0], latency='1ns')
system.memory.port = system.membus.mem_side_ports
system.system_port = system.membus.cpu_side_ports
mysqld = str(rootfs / 'usr/sbin/mysqld')
system.workload = SEWorkload.init_compatible(mysqld)
# RedirectPath normalizes app_path with a trailing slash: /p5 itself must
# also exist for MySQL's realpath/PID parent validation.
(run / 'overlay/p5').mkdir(parents=True, exist_ok=True)
(run / 'overlay/tmp').mkdir(parents=True, exist_ok=True)
system.redirect_paths = [RedirectPath(app_path='/p5', host_paths=[str(run)]),
                         RedirectPath(app_path='/', host_paths=[str(run / 'overlay'), str(rootfs)])]
server_args = ['--no-defaults', '--user=root', '--basedir=/usr', '--datadir=/p5/n0/data',
               '--socket=/p5/n0/mysql.sock', '--pid-file=/p5/n0/mysql.pid',
               '--log-error=/p5/n0/server-' + args.stage + '.err',
               '--skip-networking', '--mysqlx=0', '--skip-log-bin',
               '--innodb-use-native-aio=0', '--innodb-flush-method=fsync',
               '--innodb-buffer-pool-size=32M', '--innodb-log-buffer-size=1M',
               '--innodb-redo-log-capacity=8M', '--innodb-read-io-threads=1',
               '--innodb-write-io-threads=1', '--innodb-flush-log-at-trx-commit=1',
               '--max-connections=16']
server_args += ['--init-file=/p5/auth.sql']
servers = [Process(pid=100 + n * 1000, cmd=[str(run / ('n%d/mysqld' % n))] + [a.replace('/p5/n0/', '/p5/n%d/' % n) for a in server_args],
                   cwd='/', uid=0, euid=0, output=str(out / ('mysqld%d.log' % n)),
                   errout=str(out / ('mysqld%d.err' % n))) for n in range(args.nodes)]
client = Process(pid=10000, cmd=[args.binary, 'se-' + args.stage, '/p5', str(args.nodes), str(args.epoch), '0'],
                 cwd='/', uid=0, euid=0, output=str(out / 'p5.log'), errout=str(out / 'p5.err'))
# Reserve the last 128MiB, outside the normal SE allocation pool. One mapping
# is inherited by all P5 pthreads. No writable file mmap or host DSM shortcut.
shared_bytes = args.nodes * (128 << 20)
shared_pa, shared_va = memory_bytes - shared_bytes, 0x2000000000
client.defer_map(shared_va, shared_pa, shared_bytes, cacheable=True)
for i, cpu in enumerate(system.cpu):
    cpu.icache_port = system.membus.cpu_side_ports
    cpu.dcache_port = system.membus.cpu_side_ports
    cpu.workload = client if i == args.contexts - 1 else servers[i % args.nodes]
    cpu.createThreads()
    for isa in cpu.isa:
        isa.release_se = Release()
    cpu.createInterruptController()
root = Root(full_system=False, system=system)
# The memory object still covers shared PA; only allocatable ranges exclude it.
system.mem_ranges = [AddrRange(0, size=shared_pa)]
(out / 'p5-config.json').write_text(json.dumps(dict(
    servers=[s.cmd for s in servers], client=client.cmd, contexts=args.contexts,
    clock='one gem5 event queue, clock_gettime from curTick',
    dsm=dict(va=shared_va, pa=shared_pa, bytes=shared_bytes,
             backend='P2 primitives / classic Atomic memory, not CHI UBCC'),
    device='P3_PERSISTENT_DEVICE=1', rootfs=str(rootfs), run_dir=str(run)), indent=2) + '\n')
m5.instantiate()
event = m5.simulate(args.ticks)
print('P5-SE-EXIT', event.getCause(), 'code', event.getCode(), 'tick', m5.curTick())
if event.getCause() != 'exiting with last active thread context' or event.getCode():
    raise SystemExit(1)
