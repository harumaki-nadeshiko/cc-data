"""Freeze drain-only inputs despite concurrent P6 application development."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

assert Path('/.dockerenv').exists(), 'Docker required'
root = Path(__file__).resolve().parents[2]
out = root/'build/tigon/drain-study'
out.mkdir(exist_ok=False)
shutil.copytree(root/'build/tigon/source', out/'source')
# Reconstruct the previously tested ordinary metadata store in this private
# build only. Do not edit the concurrently maintained P6 application overlay.
helper = out/'source/protocol/TwoPLPasha/TwoPLPashaHelper.h'
text = helper.read_text()
text = text.replace('tigon_dsm::metadata_atomic64 atomic_word',
                    'tigon_dsm::atomic64 atomic_word')
helper.write_text(text)
for name in ('platform.h', 'platform.cc'):
    target = out/'include/apps/tigon'/name
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(root/'apps/tigon'/name, target)
shutil.copy2(root/'build/tigon/isolated/gem5/build/ARM/gem5.opt', out/'gem5-before.opt')
sources = sorted(str(p) for directory in ('common', 'protocol/Pasha',
    'protocol/TwoPLPasha', 'protocol/SundialPasha', 'core')
    for p in (out/'source'/directory).rglob('*.cpp'))
commands = []
for workload in ('ycsb', 'tpcc'):
    cmd = ['aarch64-linux-gnu-g++', '-std=c++17', '-O1', '-g', '-pthread',
        '-I'+str(out/'include'), '-I'+str(root), '-I'+str(out/'source'),
        '-I'+str(root/'apps/tigon/upstream/dependencies/cxlalloc'),
        '-include', 'unistd.h', '-include', 'array', '-include', 'algorithm',
        '-include', 'gflags/gflags.h', '-march=armv8-a', '-mno-outline-atomics',
        '-static', str(out/'source'/('bench_'+workload+'.cpp'))] + sources + [
        str(out/'include/apps/tigon/platform.cc'),
        '-L'+str(root/'build/tigon/deps-arm/lib'),
        '-I'+str(root/'build/tigon/deps-arm/include'), '-lglog', '-lgflags',
        '-Wl,--whole-archive', '-lpthread', '-Wl,--no-whole-archive',
        '-o', str(out/('bench_'+workload+'.elf'))]
    commands.append(cmd)
    subprocess.run(cmd, cwd=root, check=True)
files = [p for p in out.rglob('*') if p.is_file()]
(out/'inputs.json').write_text(json.dumps(dict(metadata='ordinary-store baseline',
    commands=commands, sha256={str(p.relative_to(out)):
    hashlib.sha256(p.read_bytes()).hexdigest() for p in files}), indent=2)+'\n')
print('Frozen drain inputs:', out, flush=True)
