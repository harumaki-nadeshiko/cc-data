#!/usr/bin/env python3
"""Docker-only isolated P4 YCSB overlay/build; never rewrites P6 outputs."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def replace(path, before, after):
    text = path.read_text()
    assert text.count(before) == 1, (str(path), before)
    path.write_text(text.replace(before, after))


def main():
    if not Path('/.dockerenv').exists():
        raise SystemExit('Docker ubcc-dev:ubuntu20.04 required')
    p = argparse.ArgumentParser(__doc__)
    p.add_argument('--out', type=Path, default=ROOT / 'build/phase4')
    a = p.parse_args()
    out = a.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    source = out / 'source'
    # Copy the existing, already adapted real upstream sources. Pin every file,
    # not a misleading claim that today's dirty source matches an older ELF.
    shutil.copytree(ROOT / 'build/tigon/source', source)
    inputs = {str(f.relative_to(ROOT)): sha(f) for f in
               sorted((ROOT / 'build/tigon/source').rglob('*')) if f.is_file()}
    frozen_inputs = {str(f.relative_to(source)): sha(f) for f in source.rglob('*') if f.is_file()}
    assert frozen_inputs == {str(Path(k).relative_to('build/tigon/source')): v for k, v in inputs.items()}, 'P6 source changed while snapshotting'
    replace(source / 'core/Executor.h',
            'random(reinterpret_cast<uint64_t>(this))',
            'random(strtoull(getenv("TIGON_SEED"), nullptr, 10) + coordinator_id * 65537 + id)')
    replace(source / 'benchmark/ycsb/Workload.h', 'auto random_seed = Time::now();',
            'auto random_seed = strtoull(getenv("TIGON_SEED"), nullptr, 10) + coordinator_id * 65537 + transactionId;\n'
            '                fprintf(stdout, "P4 INPUT node=%zu index=%lld seed=%llu partition=%zu\\n", coordinator_id, transactionId, (unsigned long long)random_seed, partition_id);')
    replace(source / 'core/Executor.h', 'auto result = transaction->execute(id);',
            'const auto p4_send = tigon_dsm::monotonic_ns();\n'
            '                fprintf(stdout, "P4 REQUEST node=%zu id=%llu send_ns=%llu\\n", coordinator_id, (unsigned long long)transaction->transaction_id, (unsigned long long)p4_send);\n'
            '                auto result = transaction->execute(id);')
    replace(source / 'core/Executor.h', 'if (commit) {\n                                                // for correctness test',
            'fprintf(stdout, "P4 RETURN node=%zu id=%llu response_ns=%llu commit=%d\\n", coordinator_id, (unsigned long long)transaction->transaction_id, (unsigned long long)tigon_dsm::monotonic_ns(), int(commit));\n'
            '                                        if (commit) {\n                                                // for correctness test')
    # execute() aborts do not enter protocol.commit: record those returns as well.
    for label in ('ABORT_NORETRY', 'ABORT'):
        anchor = ('} else if (result == TransactionResult::ABORT_NORETRY) {' if label == 'ABORT_NORETRY'
                  else 'CHECK(result == TransactionResult::ABORT);')
        replace(source / 'core/Executor.h', anchor, anchor +
                '\n                    fprintf(stdout, "P4 RETURN node=%zu id=%llu response_ns=%llu commit=0\\n", coordinator_id, (unsigned long long)transaction->transaction_id, (unsigned long long)tigon_dsm::monotonic_ns());')
    deps = ROOT / 'build/tigon/deps-arm'
    cpp = sorted(f for directory in ('common', 'protocol/Pasha', 'protocol/TwoPLPasha',
                                     'protocol/SundialPasha', 'core')
                 for f in (source / directory).rglob('*.cpp'))
    command = ['aarch64-linux-gnu-g++', '-std=c++17', '-O1', '-g', '-pthread',
               '-I' + str(ROOT), '-I' + str(source),
               '-I' + str(ROOT / 'apps/tigon/upstream/dependencies/cxlalloc'),
               '-include', 'unistd.h', '-include', 'array', '-include', 'algorithm',
               '-include', 'gflags/gflags.h', '-march=armv8-a', '-mno-outline-atomics', '-static',
               str(source / 'bench_ycsb.cpp')] + list(map(str, cpp)) + [
               str(ROOT / 'apps/tigon/platform.cc'), '-L' + str(deps / 'lib'),
               '-I' + str(deps / 'include'), '-lglog', '-lgflags',
               '-Wl,--whole-archive', '-lpthread', '-Wl,--no-whole-archive',
               '-o', str(out / 'bench_ycsb.elf')]
    for f in [ROOT / 'apps/tigon/platform.cc', ROOT / 'apps/tigon/platform.h',
               ROOT / 'scripts/phase4_prepare.py', ROOT / 'apps/tigon/upstream.lock.json'] + sorted((ROOT / 'apps/dsm').glob('*.h')) + list((deps / 'lib').glob('*.a')):
        inputs[str(f.relative_to(ROOT))] = sha(f)
    receipt = dict(inputs=inputs, command=command, compiler=subprocess.check_output(
        ['aarch64-linux-gnu-g++', '--version'], text=True), seed_contract='TIGON_SEED + node*65537 + transaction index; not wall time',
        oracle='NOT_IMPLEMENTED', ordering='request/return ns only; no delivery timestamp')
    (out / 'build.json').write_text(json.dumps(receipt, indent=2) + '\n')
    subprocess.run(command, check=True, cwd=ROOT)
    receipt['binary_sha256'] = sha(out / 'bench_ycsb.elf')
    receipt['overlay_sha256'] = {str(f.relative_to(source)): sha(f) for f in sorted(source.rglob('*')) if f.is_file()}
    (out / 'build.json').write_text(json.dumps(receipt, indent=2) + '\n')


if __name__ == '__main__':
    main()
