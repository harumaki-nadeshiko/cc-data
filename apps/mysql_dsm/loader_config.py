"""Minimal same-System dynamic-loader comparison, no datadir or DSM involved."""
import argparse
import json
import os
from pathlib import Path
import m5
from m5.objects import (System, SrcClockDomain, VoltageDomain, ArmAtomicSimpleCPU,
                        SystemXBar, AddrRange, SimpleMemory, Process, SEWorkload, Root, RedirectPath)
from m5.objects.ArmISA import ArmDefaultSERelease
p = argparse.ArgumentParser()
p.add_argument('--binary', required=True)
p.add_argument('--rootfs', required=True)
p.add_argument('--arg', action='append', default=[])
p.add_argument('--processes', type=int, choices=(1, 2), default=2)
p.add_argument('--no-zero-pages', action='store_true', help='diagnostic only; not a production fix')
p.add_argument('--no-device', action='store_true')
p.add_argument('--page-owner-probe', action='store_true')
p.add_argument('--ticks', type=int, default=100000000000)
a = p.parse_args()
out = Path(m5.options.outdir).resolve()
rootfs = Path(a.rootfs).resolve()
repo = Path(__file__).resolve().parents[2]
from _m5 import loader
loader.setInterpDir(str(rootfs))
os.environ['P3_GUEST_ROOT'] = str(rootfs)
os.environ['P3_PERSISTENT_DEVICE'] = '1'
if a.no_device:
    os.environ.pop('P3_PERSISTENT_DEVICE', None)
manifest = json.loads((repo / 'configs/phase3/syscall_manifest.json').read_text())
(out / 'syscalls.allow').write_text('\n'.join(x for g in ('allow', 'passthrough', 'implement') for x in manifest[g]) + '\n')
os.environ['P3_SYSCALL_ALLOW'] = str(out / 'syscalls.allow')
class Release(ArmDefaultSERelease):
    extensions = [str(x) for x in ArmDefaultSERelease().extensions if str(x) != 'FEAT_PMULL']
system = System(mem_mode='atomic', mem_ranges=[AddrRange('2GiB')])
system.clk_domain = SrcClockDomain(clock='2GHz', voltage_domain=VoltageDomain())
system.membus = SystemXBar()
system.memory = SimpleMemory(range=system.mem_ranges[0], latency='1ns')
system.memory.port = system.membus.mem_side_ports
system.system_port = system.membus.cpu_side_ports
system.workload = SEWorkload.init_compatible(a.binary)
system.redirect_paths = [RedirectPath(app_path='/p5', host_paths=[str(out)]),
                         RedirectPath(app_path='/', host_paths=[str(rootfs)])]
processes = [Process(pid=100 + i * 1000, cmd=[a.binary] + a.arg + ([str(i)] if a.page_owner_probe else []), cwd='/',
                    uid=0, euid=0, zeroPages=not a.no_zero_pages,
                    output=str(out / f'guest{i}.log'), errout=str(out / f'guest{i}.err'))
             for i in range(a.processes)]
system.cpu = [ArmAtomicSimpleCPU(cpu_id=i) for i in range(8 * a.processes)]
for i, cpu in enumerate(system.cpu):
    cpu.workload = processes[i % a.processes]
    cpu.icache_port = system.membus.cpu_side_ports
    cpu.dcache_port = system.membus.cpu_side_ports
    cpu.createThreads()
    for isa in cpu.isa:
        isa.release_se = Release()
    cpu.createInterruptController()
root = Root(full_system=False, system=system)
m5.instantiate()
e = m5.simulate(a.ticks)
print('LOADER-EXIT', e.getCause(), e.getCode(), m5.curTick())
if e.getCause() != 'exiting with last active thread context' or e.getCode():
    raise SystemExit(1)
