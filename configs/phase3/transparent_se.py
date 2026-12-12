"""Unmodified Linux guest syscall path; no request/reply or m5 application ABI."""
import argparse
import os
import json
from pathlib import Path
import m5
from m5.objects import (System, SrcClockDomain, VoltageDomain, ArmAtomicSimpleCPU,
                        ArmTimingSimpleCPU, ArmO3CPU, SystemXBar, AddrRange,
                         SimpleMemory, Process, SEWorkload, Root, RedirectPath)
from m5.objects import Cache
from m5.objects.ArmISA import ArmDefaultSERelease


class Phase3SERelease(ArmDefaultSERelease):
    # Local SE-only feature advertisement; no decoder/global-release change.
    extensions = [str(feature) for feature in ArmDefaultSERelease().extensions
                  if str(feature) != "FEAT_PMULL"]

parser = argparse.ArgumentParser()
parser.add_argument("--binary", required=True)
parser.add_argument("--arg", action="append", default=[])
parser.add_argument("--rootfs")
parser.add_argument("--cwd", default=os.getcwd())
parser.add_argument("--disable-device", action="store_true")
parser.add_argument("--default-se-release", action="store_true",
                    help="probe-only control using the unchanged default release")
parser.add_argument("--capture-id-checkpoint", action="store_true",
                    help="probe-only startup checkpoint for actual ISA ID register audit")
parser.add_argument("--cpu", choices=("atomic", "timing", "o3"), default="atomic")
parser.add_argument("--cores", type=int, default=1)
parser.add_argument("--caches", action="store_true",
                    help="private coherent classic L1s for timing/O3 CPUs")
parser.add_argument("--ticks", type=int, default=1000000000000)
args = parser.parse_args()
if args.caches and args.cpu == "atomic":
    parser.error("--caches requires timing or o3")
if args.rootfs:
    from _m5 import loader
    loader.setInterpDir(args.rootfs)
    os.environ["P3_GUEST_ROOT"] = args.rootfs
if args.disable_device:
    os.environ.pop("P3_PERSISTENT_DEVICE", None)
else:
    os.environ["P3_PERSISTENT_DEVICE"] = "1"
    manifest_path = Path(__file__).with_name("syscall_manifest.json")
    manifest = json.loads(manifest_path.read_text())
    allowed = [name for group in ("allow", "passthrough", "implement") for name in manifest[group]]
    assert len(allowed) == len(set(allowed)) and not set(allowed).intersection(manifest["deny"])
    allow_path = Path(m5.options.outdir).resolve() / "syscalls.allow"
    allow_path.parent.mkdir(parents=True, exist_ok=True)
    allow_path.write_text("\n".join(sorted(allowed)) + "\n")
    os.environ["P3_SYSCALL_ALLOW"] = str(allow_path)
system = System(mem_mode="atomic" if args.cpu == "atomic" else "timing",
                mem_ranges=[AddrRange("4GiB")])
system.clk_domain = SrcClockDomain(clock="2GHz", voltage_domain=VoltageDomain())
cpu_type = {"atomic": ArmAtomicSimpleCPU, "timing": ArmTimingSimpleCPU, "o3": ArmO3CPU}[args.cpu]
system.cpu = [cpu_type(cpu_id=i) for i in range(args.cores)]
system.membus = SystemXBar()
system.memory = SimpleMemory(range=system.mem_ranges[0], latency="1ns")
system.memory.port = system.membus.mem_side_ports
system.system_port = system.membus.cpu_side_ports
system.workload = SEWorkload.init_compatible(args.binary)
process = Process(cmd=[args.binary] + args.arg, cwd=args.cwd, uid=0, euid=0, gid=0, egid=0,
                  output=str(Path(m5.options.outdir).resolve() / "guest.log"),
                  errout=str(Path(m5.options.outdir).resolve() / "guest.err"))
if args.rootfs:
    system.redirect_paths = [RedirectPath(app_path="/", host_paths=[args.rootfs])]
for cpu in system.cpu:
    if args.caches:
        cpu.icache = Cache(size="32KiB", assoc=2, tag_latency=1,
                           data_latency=1, response_latency=1,
                           mshrs=4, tgts_per_mshr=20, is_read_only=True)
        cpu.dcache = Cache(size="32KiB", assoc=2, tag_latency=1,
                           data_latency=1, response_latency=1,
                           mshrs=16, tgts_per_mshr=20)
        cpu.icache_port = cpu.icache.cpu_side
        cpu.dcache_port = cpu.dcache.cpu_side
        cpu.icache.mem_side = system.membus.cpu_side_ports
        cpu.dcache.mem_side = system.membus.cpu_side_ports
    else:
        cpu.icache_port = system.membus.cpu_side_ports
        cpu.dcache_port = system.membus.cpu_side_ports
    cpu.workload = process
    cpu.createThreads()
    if not args.disable_device and not args.default_se_release:
        for isa in cpu.isa:
            isa.release_se = Phase3SERelease()
    cpu.createInterruptController()
release_features = [str(feature) for feature in system.cpu[0].isa[0].release_se.extensions]
assert args.disable_device or args.default_se_release or (
    "FEAT_PMULL" not in release_features and
    all(feature in release_features for feature in
        ("FEAT_AES", "FEAT_SHA1", "FEAT_SHA256", "FEAT_CRC32")))
release_manifest = dict(policy="default" if args.disable_device or args.default_se_release else "phase3-no-pmull",
                        knob="cpu.isa[].release_se", extensions=release_features)
(Path(m5.options.outdir).resolve() / "release.json").write_text(json.dumps(release_manifest, indent=2) + "\n")
print("P3-SE-RELEASE", json.dumps(release_manifest))
root = Root(full_system=False, system=system)
m5.instantiate()
if args.capture_id_checkpoint:
    m5.checkpoint(str(Path(m5.options.outdir).resolve() / "id-checkpoint"))
event = m5.simulate(args.ticks)
print("P3-SE-EXIT", event.getCause(), "code", event.getCode(), "tick", m5.curTick())
if event.getCause() != "exiting with last active thread context" or event.getCode():
    raise SystemExit(1)
