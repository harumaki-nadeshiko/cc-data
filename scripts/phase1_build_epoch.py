#!/usr/bin/env python3
"""Single frozen Phase1 epoch; execute only in ubcc-dev:ubuntu20.04.

All independent native/reference/workload tasks are attempted even if another
task or test fails. Tests never run simulations; the exact 48 R2 simulations
belong to the unified matrix DAG, not this build epoch.
"""
import argparse
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import phase1_artifacts as frozen
import run_se_atomic_matrix as legacy

ROOT = frozen.ROOT
COMMON = ['g++', '-std=c++17', '-O2', '-Wall', '-Wextra', '-I.']
REFERENCE_SOURCES = {
    'se_contract': (['tools/se_contract_reference_test.cc', 'gem5/src/sim/sync_wait.cc'],
                    ['-Itools/se_test_stubs', '-Igem5/src']),
    'atomic_rmw': (['tools/atomic_rmw_reference_test.cc'], []),
    'atomic_liveness': (['tools/atomic_liveness_reference_test.cc'], []),
    'coherence_message_abi': (['tools/coherence_message_abi_test.cc'], []),
    'ha_controller': (['tools/ha_controller_reference_test.cc',
                       'modules/hamodule/FlatBitmapDirectory.cc',
                       'modules/hamodule/HAController.cc'], []),
    'capacity_waiter_liveness': (['tools/capacity_waiter_liveness_test.cc',
                                 'modules/ubiomodule/UBCCController.cc',
                                 'modules/ubiomodule/ResidentDir.cc',
                                 'modules/ubiomodule/BackstoreSchemaH64.cc',
                                 'modules/ubiomodule/NodeAddressMap.cc',
                                 'framework/Log.cc'], []),
    'outer_order': (['tools/outer_order_reference_test.cc'], []),
}
TESTS = ('atomic_verify', 'protocol_watchdog', 'se_primitives_verify',
          'se_atomic_matrix', 'memory_order_verify', 'phase1_wrapup_matrix', 'pristine_o3')


def workloads():
    result = {(tc, n, 1) for n in (1, 2, 8) for tc in range(241, 249)}
    result |= {(tc, n, 1) for n in (2, 8) for tc in (2, 249, 250, 251, 252, 253)}
    result |= {(255, 8, 1), (246, 2, 2), (248, 2, 2)}
    result |= {(tc, n, s) for tc in (254,) + tuple(range(256, 265))
               for n, s in ((2, 1), (8, 1), (2, 2))}
    return sorted(result)


class Epoch:
    def __init__(self, logs):
        self.logs = logs
        self.gates = {}

    def run(self, name, command, env=None):
        started = time.time()
        path = self.logs / (name + '.log')
        try:
            with path.open('w') as stream:
                stream.write('COMMAND ' + json.dumps(list(map(str, command))) + '\n')
                stream.flush()
                result = subprocess.run(list(map(str, command)), cwd=ROOT, env=env,
                                        stdout=stream, stderr=subprocess.STDOUT)
                code = result.returncode
            row = dict(status='PASS' if code == 0 else 'FAIL', exit_code=code)
        except Exception as error:
            row = dict(status='FAIL', exit_code=125, reason=f'{type(error).__name__}: {error}')
        row.update(command=list(map(str, command)), log=str(path.relative_to(ROOT)),
                   started=started, elapsed_sec=round(time.time() - started, 3))
        self.gates[name] = row
        print(f'[EPOCH] {name}: {row["status"]} ({row["elapsed_sec"]}s)', flush=True)
        return row

    def blocked(self, name, reason):
        self.gates[name] = dict(status='BLOCKED', reason=reason)

    def aggregate(self, name, children):
        passed = all(self.gates.get(child, {}).get('status') == 'PASS' for child in children)
        self.gates[name] = dict(status='PASS' if passed else 'FAIL', children=children)
        return passed

    def reference(self, name, sources, flags):
        binary = ROOT / 'build/m1/bin' / (name + '_reference_test' if name !=
                 'coherence_message_abi' else 'coherence_message_abi_test')
        build = self.run('compile_reference_' + name,
                         COMMON + flags + sources + ['-o', str(binary)])
        gate = 'reference_' + name
        if build['status'] != 'PASS':
            self.blocked(gate, 'reference compilation failed')

    def workload(self, tc, nodes, sockets):
        name = f'tc{tc}_{nodes}n{sockets}s.elf'
        path = ROOT / 'build/m1/workloads' / name
        env = dict(os.environ, NUM_NODES=str(nodes), NUM_SOCKETS=str(sockets),
                   WORKLOAD_OUT=str(path), EP_SE_TEST_ROUNDS='1000',
                   M1_ROUNDS='1000', M1_SEED='101', EP_ORDER_ROUNDS='1000',
                   EP_ORDER_SEED='101', EP_ORDER_DOMAIN='split-ISH',
                   EP_ORDER_TC=str(tc), EP_CPU_MODEL='o3' if tc == 254 or tc >= 256 else 'timing')
        build = self.run('compile_' + name, ['bash', 'scripts/compile_workload.sh', str(tc)], env)
        gate = 'workload_' + name
        if build['status'] != 'PASS':
            self.blocked(gate, 'workload compilation failed')
            return
        # Every workload, including TC254 and the old regression set, has an
        # archived disassembly and sidecar digest from this same epoch.
        try:
            with path.with_suffix('.elf.disasm').open('w') as stream:
                code = subprocess.run(['aarch64-linux-gnu-objdump', '-d', str(path)], cwd=ROOT,
                                      stdout=stream, stderr=subprocess.STDOUT).returncode
            path.with_suffix('.elf.sha256').write_text(frozen.sha256(path) + '  ' + name + '\n')
            self.gates[gate] = dict(status='PASS' if code == 0 else 'FAIL',
                                    exit_code=code, sha256=frozen.sha256(path))
        except Exception as error:
            self.gates[gate] = dict(status='FAIL', reason=str(error))

    def framework(self):
        backend = os.environ.get('FRAMEWORK_BACKEND', 'local')
        library = Path(os.environ.get('FRAMEWORK_BACKEND_LIB',
                                     f'build/framework/lib/libframework_{backend}.a'))
        if not library.is_absolute():
            library = ROOT / library
        if backend == 'local' and not os.environ.get('FRAMEWORK_BACKEND_LIB'):
            self.run('framework', ['bash', 'scripts/build_framework.sh'])
        elif library.is_file():
            self.gates['framework'] = dict(status='PASS', provided_library=str(library),
                                           sha256=frozen.sha256(library))
        else:
            self.gates['framework'] = dict(status='FAIL', reason='missing selected framework library')

    def native(self):
        # The three native link tasks remain independent after framework failure.
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
            futures = [pool.submit(self.run, 'native_' + name,
                                   ['bash', f'scripts/build_{name}.sh'])
                       for name in ('ubio', 'networksim', 'barrier')]
            for future in futures:
                future.result()
        self.aggregate('native', ['framework', 'native_ubio', 'native_networksim', 'native_barrier'])

    def model(self, args):
        official = ROOT / 'scripts/phase1_herd_gate.sh'
        if not official.is_file():
            self.blocked('model', 'missing official pinned herd bootstrap/model gate')
            return
        gate = self.run('model', ['bash', official])
        receipt = ROOT / 'build/m1/litmus/model-verification.json'
        if gate['status'] != 'PASS':
            return
        try:
            data = json.loads(receipt.read_text())
            if data.get('status') != 'VERIFIED':
                raise ValueError('model receipt is not independently VERIFIED')
            self.gates['model']['receipt_sha256'] = frozen.sha256(receipt)
            self.gates['model']['receipt'] = 'build/m1/litmus/model-verification.json'
            # Identity alias only. Relative evidence is always resolved from
            # the original receipt parent, never this alias location.
            frozen.write_json(ROOT / 'build/m1/model-receipt.json',
                              dict(receipt=self.gates['model']['receipt'],
                                   sha256=self.gates['model']['receipt_sha256'], status='VERIFIED'))
        except (OSError, ValueError) as error:
            self.gates['model'].update(status='FAIL', reason=str(error))


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--jobs', type=int, default=int(os.environ.get('M1_BUILD_JOBS', '64')),
                   help='gem5 build workers; default 64, capped by RAM and CPU headroom')
    p.add_argument('--workload-jobs', type=int, default=8)
    p.add_argument('--extra-build-epochs', type=int,
                   help='override counted additional repair epochs (normally inferred from prior epoch)')
    return p


def main():
    p = parser()
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('Docker ubcc-dev:ubuntu20.04 required; no host fallback')
    if args.jobs < 1 or args.workload_jobs < 1 or (args.extra_build_epochs is not None and args.extra_build_epochs < 0):
        p.error('build jobs must be positive; extra epoch count must be nonnegative')
    started = time.time()
    source = frozen.source_snapshot()
    cpu_count = len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else os.cpu_count()
    ram = legacy.available_ram_gib()
    # Reserve room for the concurrent native/reference/workload tasks; estimate
    # 3 GiB per generated gem5 translation unit instead of oversubscribing RAM.
    jobs = min(args.jobs, max(1, cpu_count - 16), max(1, (ram - 24) // 3))
    build = ROOT / 'build/m1'
    previous_path = build / 'epoch.json'
    previous = json.loads(previous_path.read_text()) if previous_path.is_file() else None
    if args.extra_build_epochs is None:
        args.extra_build_epochs = 0 if previous is None else previous.get('metadata', {}).get('extra_build_epochs', 0) + 1
    logs = build / ('epoch-' + time.strftime('%Y%m%d-%H%M%S') + '-' + str(os.getpid()))
    logs.mkdir(parents=True)
    for name in ('bin', 'workloads'):
        (build / name).mkdir(exist_ok=True)
    epoch = Epoch(logs)
    if ram < 32:
        epoch.gates['resource_budget'] = dict(status='FAIL', reason='less than 32 GiB build headroom')
        # Do not silently attempt a memory-unsafe integration build.
        for name in frozen.REQUIRED_GATES:
            epoch.blocked(name, 'insufficient Docker/host build RAM')
    else:
        epoch.run('protocol_mirror', ['cmp', 'protocol/CoherenceMessage.hh',
                                     'gem5/src/mem/ruby/protocol/chi/ep/CoherenceMessage.hh'])
        # gem5 and ubio consume the framework archive. Complete its replacement
        # before either final linker can race an in-place archive rebuild.
        epoch.framework()
        with concurrent.futures.ThreadPoolExecutor(max_workers=3) as major:
            native = major.submit(epoch.native)
            gem5 = major.submit(epoch.run, 'gem5', ['scons', '-C', 'gem5',
                                str(ROOT / 'build/ARM/gem5.opt'), '-j' + str(jobs)])
            with concurrent.futures.ThreadPoolExecutor(max_workers=args.workload_jobs) as small:
                futures = [small.submit(epoch.reference, name, sources, flags)
                           for name, (sources, flags) in REFERENCE_SOURCES.items()]
                futures += [small.submit(epoch.workload, tc, n, s) for tc, n, s in workloads()]
                for future in futures:
                    try:
                        future.result()
                    except Exception as error:
                        print('[EPOCH] independent task exception: ' + str(error), flush=True)
            epoch.aggregate('workloads', [f'workload_tc{tc}_{n}n{s}s.elf' for tc, n, s in workloads()])
            # All reference executables were compiled independently above. Run
            # only after the entire independent build queue has been attempted.
            for name in REFERENCE_SOURCES:
                gate = 'reference_' + name
                if epoch.gates.get('compile_reference_' + name, {}).get('status') == 'PASS':
                    filename = name + '_reference_test' if name != 'coherence_message_abi' else 'coherence_message_abi_test'
                    epoch.run(gate, [ROOT / 'build/m1/bin' / filename])
            # Model and Python tests are independent of gem5/native linking.
            epoch.model(args)
            for name in TESTS + ('phase1_scope_reference',):
                directory = 'scripts' if name == 'phase1_scope_reference' else 'tests/e2e'
                path = ROOT / directory / ('test_' + name + '.py')
                if not path.is_file():
                    epoch.blocked('test_' + name, 'required test module is missing')
                else:
                    epoch.run('test_' + name, [sys.executable, '-m', 'unittest', 'discover',
                               '-s', directory, '-p', path.name, '-v'])
            for task in (native, gem5):
                try:
                    task.result()
                except Exception as error:
                    print('[EPOCH] major task exception: ' + str(error), flush=True)
    metadata = dict(git_revision=frozen.git_revision(), docker_image='ubcc-dev:ubuntu20.04',
                    gem5_jobs=jobs, requested_gem5_jobs=args.jobs, ram_80_percent_gib=ram,
                    workload_jobs=args.workload_jobs, extra_build_epochs=args.extra_build_epochs,
                    previous_epoch_sha256=previous.get('epoch_sha256') if previous else None,
                    logs=str(logs.relative_to(ROOT)),
                    regression='exact r2_fix_retest.gate(1000), scheduled by unified sweep')
    result = frozen.seal_epoch(epoch.gates, started, time.time(), metadata, initial_source=source)
    frozen.write_json(logs / 'epoch.json', result)
    print(f'[EPOCH] {result["status"]}: build/m1/epoch.json', flush=True)
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
