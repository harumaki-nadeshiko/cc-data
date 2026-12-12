"""P5 split node CHI/EP config. Imports production components, never P1/P2 harness."""
import argparse
import json
import os
from pathlib import Path
import sys
sys.setrecursionlimit(20000)
repo = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(repo / 'gem5/configs'))
import m5
from m5.objects import (ArmSystem, ArmO3CPU, ArmTimingSimpleCPU, SrcClockDomain, VoltageDomain,
                        Process, SEWorkload, Root, AddrRange, AbstractMemory, RedirectPath)
from m5.objects.ArmISA import ArmDefaultSERelease
from ruby.CHI_basic_framework_config import NodeConfig
import ruby.CHI_ubcc_framework as production

# P5 functional simulation cache geometry (capacity only; no protocol change).
_BaseCluster = production.ClusterCHI_RNF
class _P5Cluster(_BaseCluster):
    def __init__(self, cpus, ruby_system, cache_line_size, **kwargs):
        kwargs['l1i_size'] = '128kB'
        kwargs['l1d_size'] = '128kB'
        kwargs['l2_size'] = '2MB'
        super().__init__(cpus, ruby_system, cache_line_size, **kwargs)
production.ClusterCHI_RNF = _P5Cluster
from ruby import Ruby
import ruby.CHI as chi
from types import SimpleNamespace

p = argparse.ArgumentParser()
p.add_argument('--node', type=int, required=True)
p.add_argument('--nodes', type=int, choices=(2, 4, 8), default=2)
p.add_argument('--binary', required=True)
p.add_argument('--mode', choices=('probe', 'version', 'prepare', 'recover', 'shutdown-probe'), default='probe')
p.add_argument('--run-dir', required=True)
p.add_argument('--rootfs', required=True)
p.add_argument('--contexts', type=int, default=2)
p.add_argument('--cpu', choices=('o3','timing'), default='o3')
p.add_argument('--ticks', type=int, default=10000000000000)
a = p.parse_args()
out = Path(m5.options.outdir).resolve()
run, rootfs = Path(a.run_dir).resolve(), Path(a.rootfs).resolve()
size = int(os.environ['DSM_SEGMENT_BYTES'])
assert size == 2 << 30 and 0 <= a.node < a.nodes and a.contexts % 2 == 0
# Override module-local geometry before construction, without editing production config.
production.DEFAULT_L = 2
production.DEFAULT_D = a.contexts // 2
chi.create_system = production.create_ubcc_system
cfg = NodeConfig(a.node, a.nodes, size, 1)
external = [NodeConfig.dsm_range_for(n, size, cfg.phy_base, 1, 0) for n in range(a.nodes)]
system = ArmSystem(mem_mode='timing', cache_line_size=64, external_memory_ranges=external)
system.mmap_using_noreserve = True
system.clk_domain = SrcClockDomain(clock='2GHz', voltage_domain=VoltageDomain())
cpu_class = ArmO3CPU if a.cpu == 'o3' else ArmTimingSimpleCPU
system.cpu = [cpu_class(cpu_id=i) for i in range(a.contexts)]
from _m5 import loader
loader.setInterpDir(str(rootfs))
system.workload = SEWorkload.init_compatible(a.binary)
manifest = json.loads((repo/'configs/phase3/syscall_manifest.json').read_text())
(out/'syscalls.allow').write_text('\n'.join(x for g in ('allow','passthrough','implement') for x in manifest[g])+'\n')
os.environ.update(P3_PERSISTENT_DEVICE='1', P3_GUEST_ROOT=str(rootfs), P3_SYSCALL_ALLOW=str(out/'syscalls.allow'))
class Release(ArmDefaultSERelease):
    extensions = [str(x) for x in ArmDefaultSERelease().extensions if str(x) != 'FEAT_PMULL']
(run/'overlay/p5').mkdir(parents=True,exist_ok=True)
(run/'overlay/tmp').mkdir(parents=True,exist_ok=True)
system.redirect_paths = [RedirectPath(app_path='/p5',host_paths=[str(run)]),
                         RedirectPath(app_path='/',host_paths=[str(run/'overlay'),str(rootfs)])]
env = ['P5_NODE='+str(a.node)]
if a.mode == 'probe':
    cmd = [a.binary,str(a.node),str(a.nodes)]
elif a.mode == 'version':
    cmd = [str(rootfs/'usr/sbin/mysqld'),'--no-defaults','--version']
else:
    cmd = [a.binary,'chi-'+a.mode,'/p5',str(a.nodes),'51001',str(a.node)]
client = Process(pid=10000,cmd=cmd,cwd='/',uid=0,euid=0,phys_pool_id=0,env=env,
                 output=str(out/'p5.log'),errout=str(out/'p5.err'))
server = None
if a.mode in ('prepare','recover','shutdown-probe'):
    base = '/p5/n'+str(a.node)
    args = ['--no-defaults','--user=root','--basedir=/usr','--datadir='+base+'/data',
            '--socket='+base+'/mysql.sock','--pid-file='+base+'/mysql.pid',
            '--log-error='+base+'/server-'+a.mode+'.err','--skip-networking','--mysqlx=0',
            '--skip-log-bin','--innodb-use-native-aio=0','--innodb-flush-method=fsync',
            '--innodb-buffer-pool-size=32M','--innodb-log-buffer-size=1M','--innodb-redo-log-capacity=8M',
            '--innodb-read-io-threads=1','--innodb-write-io-threads=1','--innodb-flush-log-at-trx-commit=1',
            '--performance-schema=OFF','--max-connections=12','--init-file=/p5/auth.sql']
    server=Process(pid=100,cmd=[str(rootfs/'usr/sbin/mysqld')]+args,cwd='/',uid=0,euid=0,phys_pool_id=0,
                   output=str(out/'mysqld.log'),errout=str(out/'mysqld.err'))
for i,cpu in enumerate(system.cpu):
    cpu.workload = server if server is not None and i != a.contexts-1 else client
    cpu.createThreads();cpu.createInterruptController()
    for isa in cpu.isa: isa.release_se=Release()
options=SimpleNamespace(num_cpus=a.contexts,num_dirs=1,num_l3caches=2,l3_size='4MB',l3_assoc=16,
    cacheline_size=64,topology='Crossbar',network='simple',router_latency=1,router_link_latency=1,
    node_link_latency=1,enable_dvm=False,chi_config=None,access_backing_store=True,
    enable_dram_powerdown=False,protocol='CHI',cpu_type=('ArmO3CPU' if a.cpu=='o3' else 'ArmTimingSimpleCPU'),simple_physical_channels=[],
    vcs_per_vnet=1,mesh_rows=1,routing_algorithm=0,garnet_deadlock_threshold=50000,xor_low_bit=0,
    network_fault_model=False,cross_links=[],cross_link_latency=0,mem_type='SimpleMemory',mem_channels=1,
    mem_channels_intlv=128,link_latency=1,link_width_bits=128,numa_high_bit=0,
    ubcc_num_nodes=a.nodes,ubcc_num_sockets=1,ubcc_local_node=a.node)
import common.FileSystemConfig as fsc
fsc.config_filesystem=lambda *args,**kwargs:None
system.mem_ranges=[AddrRange(0,size=(a.nodes-1)*(1<<40)+(2+a.nodes)*size+(128<<20))]
Ruby.create_system(options,False,system,None,system.cpu)
for cpu,seq in zip(system.cpu,system.ruby._cpu_ports): seq.connectCpuPorts(cpu)
# Only local-private pages are allocatable. DSM/routing/metadata must never be heap pools.
system.mem_ranges=cfg.all_local_private_ranges()
system.memories=[x for x in system.descendants() if isinstance(x,AbstractMemory)]
root=Root(full_system=False,system=system)
(out/'architecture.json').write_text(json.dumps(dict(node=a.node,nodes=a.nodes,mode=a.mode,
    contexts=a.contexts,cpu=a.cpu,private_bytes=size,private_pa=cfg.phy_base,segment_bytes=size,
    dsm_va=(1<<48)-(a.nodes+1)*size,dsm_pa=cfg.phy_base+2*size,profile=os.environ['EP_HA_PROFILE'],
    client=cmd,server=list(server.cmd) if server else None,
    clock='separate gem5 event queues; UBAdapter/Port conservative PDES, 1ps ticks',
    sync_ps=os.environ.get('EP_SYNC_INTERVAL_PS'),link_ps=os.environ.get('EP_LINK_LATENCY_PS')),indent=2)+'\n')
m5.instantiate()
event=m5.simulate(a.ticks)
print('P5-CHI EXIT',event.getCause(),'code',event.getCode(),'tick',m5.curTick(),flush=True)
if event.getCause() != 'exiting with last active thread context' or event.getCode(): raise SystemExit(1)
import time
end=time.monotonic()+900
while any(cpu.data_sequencer.exitResponsibilities() for cpu in system.cpu):
    if time.monotonic()>end: raise RuntimeError('P5 CHI protocol drain timeout')
    m5.simulate(1000000)
print('P5-CHI DRAIN pending=0 tick='+str(m5.curTick()),flush=True)
# Observation-only window after architectural exit: allow the existing periodic
# home-state sampler to issue a post-workload receipt before port termination.
# PASS still requires its responsibility counters to be zero, not just elapsed time.
m5.simulate(200000000)
print('P5-CHI OBSERVATION tick='+str(m5.curTick()),flush=True)
import _m5.core
_m5.core.doExitCleanup()
