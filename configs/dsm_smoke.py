"""Standalone multi-node SE configuration; no Phase-1 harness imports."""
import argparse
import os
import struct
import sys
from pathlib import Path

sys.setrecursionlimit(20000)
ROOT_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_DIR / "gem5/configs"))
import m5
from m5.objects import (ArmSystem, ArmO3CPU, SrcClockDomain,
                        VoltageDomain, Process, SEWorkload, Root, AddrRange,
                        AbstractMemory)
from ruby.CHI_basic_framework_config import DEFAULT_L, DEFAULT_D, NodeConfig
from ruby.CHI_ubcc_framework import create_ubcc_system
from ruby import Ruby
import ruby.CHI as chi

parser = argparse.ArgumentParser()
parser.add_argument("--node", type=int, required=True)
parser.add_argument("--binary", required=True)
parser.add_argument("--num-nodes", type=int, default=2)
parser.add_argument("--num-sockets", type=int, default=1)
parser.add_argument("--capacity", type=int, default=64)
parser.add_argument("--producers", type=int, default=1)
parser.add_argument("--messages", type=int, default=100000)
parser.add_argument("--rounds", type=int, default=25)
args = parser.parse_args()
if not 1 <= args.num_nodes <= 8:
    parser.error("--num-nodes must be in [1,8]")
if args.num_sockets not in (1, 2):
    parser.error("--num-sockets must be 1 or 2")
if args.capacity not in (8, 64, 1024):
    parser.error("--capacity must be 8, 64, or 1024")
if args.producers not in (1, 2, 4):
    parser.error("--producers must be 1, 2, or 4")
if args.messages < 1 or not 1 <= args.rounds <= 2000:
    parser.error("invalid messages/rounds")
size = int(os.environ.get("DSM_SEGMENT_BYTES", 128 << 20))
assert size in (128 << 20, 2 << 30)
num_nodes = args.num_nodes
num_sockets = args.num_sockets
planes = num_nodes * num_sockets
chi.create_system = create_ubcc_system
count = DEFAULT_L * DEFAULT_D
cfg = NodeConfig(args.node, num_nodes, size, num_sockets)
external = [NodeConfig.dsm_range_for(h, size, cfg.phy_base, num_sockets, s)
            for h in range(num_nodes) for s in range(num_sockets)]
system = ArmSystem(mem_mode="timing", cache_line_size=64,
                   external_memory_ranges=external)
root = Root(full_system=False, system=system)
system.mmap_using_noreserve = True
system.clk_domain = SrcClockDomain(clock="2GHz", voltage_domain=VoltageDomain())
system.cpu = [ArmO3CPU(cpu_id=i) for i in range(count)]
system.workload = SEWorkload.init_compatible(args.binary)
for i, cpu in enumerate(system.cpu):
    cpu.clk_domain = system.clk_domain
    cpu.createThreads()
    cpu.createInterruptController()
    p = Process(pid=100 + args.node * count + i, phys_pool_id=0)
    p.executable = args.binary
    p.cmd = [args.binary, str(args.node), str(i), str(size), str(num_nodes),
             str(num_sockets), str(args.capacity), str(args.producers),
             str(args.messages), str(args.rounds)]
    p.output = "append:guest.log"
    p.errout = "guest.err"
    cpu.workload = [p]

from types import SimpleNamespace
options = SimpleNamespace(
    num_cpus=count, num_dirs=1, num_l3caches=2, l3_size="256kB", l3_assoc=16,
    cacheline_size=64, topology="Crossbar", network="simple", router_latency=1,
    router_link_latency=1, node_link_latency=1, enable_dvm=False, chi_config=None,
    access_backing_store=True, enable_dram_powerdown=False, protocol="CHI",
    cpu_type="ArmO3CPU", simple_physical_channels=[], vcs_per_vnet=1,
    mesh_rows=1, routing_algorithm=0, garnet_deadlock_threshold=50000,
    xor_low_bit=0, network_fault_model=False, cross_links=[],
    cross_link_latency=0, mem_type="SimpleMemory", mem_channels=1,
    mem_channels_intlv=128, link_latency=1, link_width_bits=128, numa_high_bit=0,
    ubcc_num_nodes=num_nodes, ubcc_num_sockets=num_sockets,
    ubcc_local_node=args.node)
import common.FileSystemConfig as fsc
fsc.config_filesystem = lambda *a, **k: None
# Physical span must cover every node's private/DSM window for functional reads.
metadata = 128 << 20
max_pa = (num_nodes - 1) * (1 << 40) + (2 + planes) * size + metadata
system.mem_ranges = [AddrRange(0, size=max_pa)]
Ruby.create_system(options, False, system, None, system.cpu)
for cpu, seq in zip(system.cpu, system.ruby._cpu_ports):
    seq.connectCpuPorts(cpu)
system.mem_ranges = (cfg.all_local_private_ranges() + cfg.all_metadata_private_ranges()
                     + cfg.all_metadata_backstore_ranges() + external)
# Each SE process gets private executable pages in its own node's PA window.
with open(args.binary, "rb") as elf:
    header = elf.read(64)
    phoff = struct.unpack_from("<Q", header, 32)[0]
    entsize, num = struct.unpack_from("<HH", header, 54)
    segments = []
    for i in range(num):
        elf.seek(phoff + i * entsize)
        ph = elf.read(entsize)
        if struct.unpack_from("<I", ph)[0] == 1:
            va, length = struct.unpack_from("<Q", ph, 16)[0], struct.unpack_from("<Q", ph, 40)[0]
            segments.append((va & ~4095, (va + length + 4095) & ~4095))
pa = (args.node << 40) + 0x100000
for cpu in system.cpu:
    for begin, end in segments:
        for va in range(begin, end, 4096):
            cpu.workload[0].defer_map(va, pa, 4096, cacheable=True)
            pa += 4096
system.memories = [obj for obj in system.descendants() if isinstance(obj, AbstractMemory)]
m5.instantiate()
event = m5.simulate(100000000000)
print("DSM SIM EXIT", event.getCause(), "tick", m5.curTick())
if event.getCause() != "exiting with last active thread context":
    sys.exit(1)
