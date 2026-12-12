#!/usr/bin/env python3
"""One Docker-only Phase1 DAG: 504 short + 2,520 formal + exact 48 R2 runs.

Eight logical shards share one weighted pool. No run invokes a compiler. The
reference/checker/model gates are receipts from a single build_m1.sh epoch.
"""
import argparse
import concurrent.futures
import csv
import json
import math
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time
import uuid
import threading
import bounded_logs as logs
from archive_run_logs import archive_run

sys.path.insert(0, str(Path(__file__).resolve().parent))
import phase1_artifacts as frozen
import r2_fix_retest
import run_se_atomic_matrix as legacy
from checker_watchdog import CheckerWatchdog, termination_kind

ROOT = frozen.ROOT
TOPOS = ('2n1s', '8n1s', '2n2s')
ARMS = ('vanilla', 'optimized', 'ha-vi')
SEEDS = (101, 211, 307, 401, 503)
VARIANTS = ('relaxed', 'ar', 'dmb-ish', 'dmb-osh', 'dmb-sy',
            'dsb-ish', 'dsb-osh', 'dsb-sy')
FINAL_STATES = ('PASS', 'FAIL', 'TIMEOUT', 'ERROR', 'BLOCKED')


def topology(topo):
    n, s = topo.rstrip('s').split('n')
    return int(n), int(s)


def cpu_mapping(topo, roles, threads=None):
    nodes, sockets = topology(topo)
    # test_e2e has four actual CPU objects per node. Socket-primary is CPU2,
    # not CPU1, in the two-socket topology.
    threads = threads or (2 if topo != '8n1s' else 1)
    cpus = [0, 2] if sockets == 2 and threads == 2 else list(range(threads))
    if roles >= nodes * threads:
        pairs = [(n, c) for c in cpus for n in range(nodes)][:roles]
    elif topo == '8n1s':
        pairs = [(n, 0) for n in range(roles)]
    elif roles <= 2:
        pairs = [(0, 0), (1, 0)][:roles]
    else:
        second = 2 if sockets == 2 else 1
        pairs = [(0, 0), (0, second), (1, 0), (1, second)][:roles]
    mapping = [dict(role=r, node=n, socket=c // 2 if sockets == 2 else 0, cpu=c)
               for r, (n, c) in enumerate(pairs)]
    return dict(roles=roles, role_map=','.join(
        '{role}:{node}:{socket}:{cpu}'.format(**row) for row in mapping),
        cpu_roles=mapping, cpus_per_node=4,
        expected_cpus=','.join(f'{n}:{c}' for n in range(nodes) for c in range(4)),
        expected_homes=','.join(str(n * sockets + s) for n in range(nodes) for s in range(sockets)),
        expected_eps=','.join(f'{n}:{s}' for n in range(nodes) for s in range(sockets)))


def configurations():
    specs = []
    for tc in range(256, 260):
        specs += [dict(tc=tc, variant=v, domain='split-ISH') for v in VARIANTS]
        specs += [dict(tc=tc, variant=v, domain='wide-ISH') for v in ('dmb-ish', 'dsb-ish')]
    specs += [dict(tc=254, variant=v, monitor=mode, domain='split-ISH')
              for v in ('context', 'migration', 'drain', 'pending-ll')
              for mode in ('legacy', 'token')]
    for tc, variants in ((260, VARIANTS[2:]), (261, ('store-order',)),
                         (262, ('queue-capacity', 'data-reorder', 'ack-loss')),
                         (263, ('release-relay', 'acquire-rmw-relay')),
                         (264, ('split-ISH', 'wide-ISH'))):
        specs += [dict(tc=tc, variant=v, domain=v if tc == 264 else 'split-ISH') for v in variants]
    result = []
    for spec in specs:
        for topo in TOPOS:
            for arm in ARMS:
                threads = 2 if topo in ('2n1s', '2n2s') or spec['tc'] in (254, 260, 261) else 1
                nodes, _ = topology(topo)
                roles = (4 if spec['tc'] == 259 else 3 if spec['tc'] == 263 else
                         1 if spec['tc'] == 254 else nodes * threads if spec['tc'] == 261 else 2)
                item = dict(spec, topo=topo, arm=arm, cpu_model='o3',
                             setup_cpu='o3', measurement_cpu='o3',
                             setup_cpu_model='o3', measurement_cpu_model='o3',
                             final_cpu='o3', final_cpu_model='o3', switches_expected=0,
                            threads=threads, cluster=f'tc{spec["tc"]}')
                item['config_id'] = ('tc{tc}-{variant}-{domain}-'.format(**item) +
                                     item.get('monitor', 'ordinary') + '-' + topo + '-' + arm)
                item.update(cpu_mapping(topo, roles, threads))
                result.append(item)
    assert len(result) == 558
    assert len({i['config_id'] for i in result}) == 558
    return result


STARTUP = {'2n1s': 30, '8n1s': 80, '2n2s': 40}


def work_units(item):
    tc = item['tc']
    nodes, _ = topology(item['topo'])
    participants = nodes * item.get('threads', 1)
    calls = 2 if item.get('entry') in ('llsc', 'llsc-token', 'llsc-legacy') else 1
    fixed = barriers = auxiliary = 0
    if tc == 241:
        ops, fixed, barriers = participants + 1, 4, 2
    elif tc == 242:
        ops, fixed = participants, 4
    elif tc == 246:
        ops, barriers = 17, 3
    elif tc in (249, 250, 251, 252, 253, 255):
        ops, calls, fixed = 1, 2, 1
        auxiliary = {249: 0, 250: 3, 251: 3, 252: 6, 253: 1, 255: 5}[tc]
    elif tc < 254:
        ops = participants * (3 if tc == 247 else 1)
        barriers = 9 if tc == 247 else 4 if tc in (244, 245) else 0
    else:
        roles = item.get('roles', 4 if tc == 259 else 3 if tc == 263 else 2)
        phases = {254: 2, 260: 4, 261: 1, 262: 3,
                  263: 2 if item.get('variant') == 'acquire-rmw-relay' else 1, 264: 3}.get(tc, 1)
        ops = roles * phases * (4 if 256 <= tc <= 259 else 2)
        calls = 2 if tc == 254 else 1
        barriers = phases * 2
    ops = item.get('logical_ops_per_round', ops)
    # fixed_ops are already primitive units, not logical operations.
    fixed *= calls
    units = item['rounds'] * ops * calls + fixed
    return dict(rounds=item['rounds'], logical_ops_per_round=ops,
                primitive_calls_per_op=calls, fixed_ops=fixed,
                barriers_per_round=barriers, auxiliary_ops_per_round=auxiliary,
                total=units)


def budget_profile(item):
    return tuple(item.get(k) for k in ('tc', 'topo', 'arm', 'entry', 'threads',
                                     'cpu_model', 'variant', 'monitor', 'domain', 'roles',
                                     'concurrency_slots'))


def budget_coefficients(item):
    # Conservative capacity-plan floor, not measured throughput. Ordinary
    # workloads also retain their historical baseline as a profile initial value.
    units = work_units(item)
    baseline = .25
    if item['tc'] >= 254 and item['tc'] != 255:
        full = {'2n1s': 300, '8n1s': 900, '2n2s': 450}[item['topo']]
        baseline = max(baseline, (full - STARTUP[item['topo']]) /
                       max(1, work_units(dict(item, rounds=1000))['total']))
    calibration = item.get('budget_calibration', {})
    return dict(sec_per_unit=max(baseline, calibration.get('sec_per_unit', 0)),
                barrier_sec=calibration.get('barrier_sec', 0), auxiliary_sec=0,
                source=calibration.get('source', 'design-floor-0.25-sec/unit'))


def prediction(item):
    u, c = work_units(item), budget_coefficients(item)
    return (STARTUP[item['topo']] + u['total'] * c['sec_per_unit'] +
            u['rounds'] * (u['barriers_per_round'] * c['barrier_sec'] +
                           u['auxiliary_ops_per_round'] * c['auxiliary_sec']))


def freeze_deadline(item, predicted=None):
    predicted = prediction(item) if predicted is None else predicted
    injection = {254: 120, 260: 240, 262: 240}.get(item['tc'], 0)
    seconds = math.ceil(max(180, 2 * predicted + 120) + injection)
    # Initial measured-progress campaign floors at <=384 weighted slots. These
    # are simulation-only budgets, not checker/EOF time or a relaxed stall gate.
    if item['tc'] == 260:
        seconds = max(seconds, math.ceil(24000 * item['rounds'] / 1000))
    if item['tc'] == 263 and item.get('variant') == 'acquire-rmw-relay':
        seconds = max(seconds, math.ceil(12000 * item['rounds'] / 1000))
    if item['tc'] == 246 and item['topo'] == '2n1s' and item.get('entry') == 'llsc':
        seconds = max(600, seconds)
    # Explicit service/capacity/retry bounds, not tick-based progress detection.
    derivation = dict(link_ticks=68000, service_ticks=3000000000,
                      max_obligations=256, retry_max_ticks=4352000,
                      retry_budget=64, injection_ticks=injection * 10**12)
    stage_ticks = (derivation['max_obligations'] *
                   (derivation['service_ticks'] + 2 * derivation['link_ticks']) +
                   derivation['retry_budget'] * derivation['retry_max_ticks'] +
                   derivation['injection_ticks'])
    return dict(predicted_sec=round(predicted, 6), timeout_sec=seconds,
                simulation_timeout_sec=seconds,
                observation_timeout_sec=item.get('observation_timeout_sec', 600),
                observation_max_sec=item.get('observation_max_sec', 1200),
                evidence_drain_timeout_sec=1200,
                 checker_tooling_stall_sec=120,
                injection_budget_sec=injection, watchdog_sample_sec=5,
                watchdog_stall_sec=120, stage_seconds=120, stage_ticks=stage_ticks,
                stage_ticks_derivation=derivation,
                budget_contract=dict(work_units(item), profile=list(budget_profile(item)),
                     coefficients=budget_coefficients(item), startup_sec=STARTUP[item['topo']],
                     predicted_sec=predicted, timeout_sec=seconds))


def expand():
    result = []
    for config in configurations():
        for stage, seeds in (('short', (101,)), ('formal', SEEDS)):
            for seed in seeds:
                rounds = 1000 if stage == 'short' or config['tc'] in (254, 260, 264) else 100000
                item = dict(config, stage=stage, seed=seed, rounds=rounds,
                            group='phase1', entry='ordinary', single_lifecycle=True)
                item['item_id'] = f'{stage}-{item["config_id"]}-s{seed}'
                item['shard'] = int(frozen.digest_json([item['config_id'], seed]), 16) % 8
                item.update(legacy.resources(item))
                item.update(freeze_deadline(item))
                result.append(item)
    # Preserve the old regression mode/entry/CPU contract exactly.
    for original in r2_fix_retest.gate(1000):
        item = dict(original, stage='regression', cluster='regression48', cpu_model='timing',
                    config_id=original['item_id'], single_lifecycle=True)
        item['item_id'] = 'regression-' + original['item_id']
        item['shard'] = int(frozen.digest_json([item['config_id'], item['seed']]), 16) % 8
        item.update(legacy.resources(item))
        item.update(freeze_deadline(item))
        result.append(item)
    for index, item in enumerate(result):
        item['index'] = index
        item['workload'] = f'build/m1/workloads/tc{item["tc"]}_{item["topo"]}.elf'
    assert len(result) == 3396
    assert len({i['item_id'] for i in result}) == 3396
    return result


def configuration_identity(item):
    # Includes every semantic/runtime knob; estimates and output paths are not
    # semantics and may be recalibrated only BEFORE a run has started.
    excluded = {'index', 'shard', 'slots', 'ram_gib', 'predicted_sec', 'timeout_sec',
                'injection_budget_sec', 'watchdog_sample_sec', 'watchdog_stall_sec',
                 'stage_seconds', 'stage_ticks', 'stage_ticks_derivation',
                  'budget_contract', 'budget_calibration',
                'identity', 'run_identity', 'session_id'}
    return {k: v for k, v in item.items() if k not in excluded}


def bind_identity(items, epoch):
    result = []
    for row in items:
        item = dict(row)
        if item['workload'] not in epoch['artifacts'] and epoch['status'] == 'PASS':
            raise ValueError('missing frozen workload: ' + item['workload'])
        item['identity'] = dict(epoch['identity'],
                                config_sha256=frozen.digest_json(configuration_identity(item)),
                                workload_sha256=epoch['artifacts'].get(item['workload']))
        item['run_identity'] = frozen.digest_json(item['identity'])
        item['session_id'] = int(item['run_identity'][:16], 16) % (2**62 - 1) + 1
        result.append(item)
    return result


def dependency_index(manifest):
    clusters = {}
    for item in manifest:
        if item['stage'] == 'short':
            clusters.setdefault(item['cluster'], []).append(item['item_id'])
    regressions = [item['item_id'] for item in manifest if item['stage'] == 'regression']
    return clusters, regressions


def resume_passes(source, manifest):
    """Only exact, fully identified PASS can be reused, including crash receipts."""
    source = frozen.repo_path(source)
    previous = legacy.read_records(source / 'manifest.json')
    expected = {item['item_id']: item for item in manifest}
    if {row.get('item_id') for row in previous} != set(expected) or len(previous) != len(manifest):
        raise ValueError('resume manifest must contain the same complete 3,396-run DAG')
    records = list(previous)
    aggregate = source / 'results.json'
    if aggregate.is_file():
        records += legacy.read_records(aggregate)
    records += [row for path in sorted((source / 'runs').glob('*/result.json'))
                for row in legacy.read_records(path)]
    carried = {}
    for row in records:
        item = expected.get(row.get('item_id'))
        if item is None:
            raise ValueError('unknown identity in resume results')
        if (row.get('identity') != item['identity'] or
                row.get('run_identity') != item['run_identity']):
            raise ValueError('resume source/binary/model/config/seed identity mismatch: ' + item['item_id'])
        # Full rows must agree with their canonical config, not just assert a digest.
        if 'tc' in row and (not set(item) <= set(row) or
                           configuration_identity({k: row[k] for k in item}) != configuration_identity(item)):
            raise ValueError('resume workload parameters differ: ' + item['item_id'])
        if row.get('status') == 'PASS':
            if row.get('exit_code') != 0 or not row.get('verified'):
                raise ValueError('resume PASS lacks successful verifier/exit receipt: ' + item['item_id'])
            carried[item['item_id']] = dict(row, resumed_from=str(source))
    clusters, regression_ids = dependency_index(manifest)
    for row in carried.values():
        if dependency_state(row, clusters, regression_ids, carried)[0] != 'READY':
            raise ValueError('resume formal PASS lacks all prerequisite PASS receipts: ' + row['item_id'])
    return carried


def dependency_state(item, by_cluster, regression_ids, results):
    if item['stage'] != 'formal':
        return 'READY', []
    deps = regression_ids + by_cluster[item['cluster']]
    failed = [key for key in deps if results.get(key, {}).get('status') in
              ('FAIL', 'TIMEOUT', 'ERROR', 'BLOCKED')]
    if failed:
        return 'BLOCKED', failed
    if all(results.get(key, {}).get('status') == 'PASS' for key in deps):
        return 'READY', []
    return 'WAIT', []


def environment(item, output, run_id, ipc):
    env = dict(os.environ)
    # A caller's ambient experiment flags must not silently change an identity.
    for key in list(env):
        if key.startswith(('M1_', 'EP_', 'E2E_', 'UBCC_', 'OURCC_', 'TIMEOUT_',
                           'PROGRESS_', 'FRAMEWORK_', 'WORKLOAD_', 'GEM5_', 'NSIM_',
                           'METRIC3_', 'L3_', 'HA_', 'PORTABLE_')):
            env.pop(key)
    nodes, sockets = topology(item['topo'])
    env.update(E2E_RUN_ID=run_id, LOG_BASE=str(output), E2E_IPC_DIR=str(ipc),
               E2E_NO_LISTENERS='1', GEM5_BIN=str(ROOT / 'build/ARM/gem5.opt'),
               M1_PREBUILT_DIR=str(ROOT / 'build/m1/workloads'),
               M1_ROUNDS=str(item['rounds']), EP_SE_TEST_ROUNDS=str(item['rounds']),
               M1_SEED=str(item['seed']), M1_SESSION_ID=str(item['session_id']),
               M1_THREADS_PER_NODE=str(item['threads']), M1_TC=str(item['tc']),
               M1_NUM_NODES=str(nodes), M1_NUM_SOCKETS=str(sockets),
               M1_BARRIER_MASK_KIND='node', M1_ENTRY=item['entry'],
               M1_FAULT_PROFILE='r2' if item['tc'] == 248 else 'none',
               EP_HA_PROFILE='ha-vi' if item['arm'] == 'ha-vi' else 'ubcc',
               UBCC_POLICY='naive' if item['arm'] == 'vanilla' else 'spill',
               UBCC_BATCH_RS='0' if item['arm'] == 'vanilla' else '1',
               EP_SILENT_UPGRADE='0' if item['arm'] == 'vanilla' else '1',
               EP_DIRECT_FWD='0', EP_CPU_MODEL=item['cpu_model'],
               EP_GEM5_OPTS='--direct-fwd=0 --silent-upgrade=' +
               ('0' if item['arm'] == 'vanilla' else '1'),
               TIMEOUT_SEC=str(item['timeout_sec']),
               PHASE1_RUN_MANIFEST=str(output / 'order_manifest.json'),
               EP_ORDER_MANIFEST=str(output / 'order_manifest.json'),
               EP_ORDER_STAGE_SECONDS=str(item['stage_seconds']),
                EP_ORDER_STAGE_TICKS=str(item['stage_ticks']))
    env.update(EP_ORDER_EVIDENCE_ROOT=str(output), EP_ORDER_DIAGNOSTIC='0', EP_COMPACT_LOGS='1')
    env.update(EP_OBSERVATION_TIMEOUT=str(item['observation_timeout_sec']),
               EP_OBSERVATION_MAX=str(item['observation_max_sec']),
               EP_DISK_RESERVE_BYTES=str(item.get('disk_reserve_bytes', 32 * 2**30)))
    if item['stage'] == 'regression':
        env.update(EP_SE_PRIMITIVES='1', EP_OUTER_ORDER='0',
                   M1_LLSC_MODE=item['llsc_mode'], M1_CONTRACT=item['contract'])
    else:
        env.update(EP_SE_PRIMITIVES='1' if item['tc'] in (254, 260, 262, 263) else '0',
                   EP_OUTER_ORDER='1', EP_ORDER_TC=str(item['tc']),
                   EP_ORDER_VARIANT=item['variant'], EP_ORDER_DOMAIN=item['domain'],
                   EP_ORDER_ROUNDS=str(item['rounds']), EP_ORDER_SEED=str(item['seed']),
                   EP_ORDER_ROLES=str(item['roles']), EP_ORDER_ROLE_MAP=item['role_map'],
                   EP_ORDER_THREADS_PER_NODE=str(item['threads']),
                   EP_ORDER_MONITOR=item.get('monitor', 'legacy'),
                   M1_LLSC_MODE=item.get('monitor', 'token' if item['tc'] == 263 else 'legacy'),
                    M1_CONTRACT='monitor-lifecycle' if item['tc'] == 254 else 'outer-order')
    return env


def stop_process(proc, output):
    """Enumerate exact owned PIDs before and after killing; never pattern-kill."""
    before = subprocess.run(['ps', '-eo', 'pid,ppid,pgid,args'], text=True,
                            stdout=subprocess.PIPE, check=True).stdout
    (output / 'processes-before-stop.txt').write_text(before)
    if (output / 'supervisor-receipts.jsonl').exists():
        os.kill(proc.pid, signal.SIGUSR1)
        watch = CheckerWatchdog(output, float(os.environ.get('EP_CHECKER_STALL_SEC', '900')),
                                float(os.environ.get('EP_CHECKER_DECODE_STALL_SEC', '900')))
        entered = time.monotonic()
        while True:
            try:
                proc.wait(timeout=40)
                break
            except subprocess.TimeoutExpired:
                watch.observe()
                if watch.remaining(time.monotonic(), entered) <= 0:
                    return dict(cleanup_error='ERROR_CLEANUP_TIMEOUT', supervisor_pid=proc.pid)
        result = logs.small_json(output / 'supervisor-result.json')
        return dict(supervisor_pid=proc.pid, remaining_pids=result['remaining_pids'],
                    cleanup_error=None)
    rows = []
    for line in before.splitlines()[1:]:
        fields = line.split(None, 3)
        if len(fields) >= 3:
            rows.append(tuple(map(int, fields[:3])))
    owned = {proc.pid}
    while True:
        expanded = owned | {pid for pid, parent, group in rows
                            if parent in owned or group == proc.pid}
        if expanded == owned:
            break
        owned = expanded
    targets = [pid for pid, _, _ in rows if pid in owned and pid != os.getpid()]
    for pid in reversed(targets):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    proc.wait(timeout=10)
    # SIGKILL delivery and threaded process teardown are asynchronous. Recheck
    # exact PIDs for a bounded interval instead of labelling a just-killed task
    # (briefly R in ps) a survivor and masking the actual TIMEOUT verdict.
    deadline = time.monotonic() + 5
    while True:
        after = subprocess.run(['ps', '-eo', 'pid,ppid,pgid,stat,args'], text=True,
                               stdout=subprocess.PIPE, check=True).stdout
        alive = {int(line.split(None, 1)[0]) for line in after.splitlines()[1:] if line.strip()}
        live = {int(fields[0]) for line in after.splitlines()[1:]
                for fields in [line.split(None, 4)] if len(fields) >= 4 and not fields[3].startswith('Z')}
        survivors = sorted(set(targets) & live)
        if not survivors or time.monotonic() >= deadline:
            break
        time.sleep(.05)
    (output / 'processes-after-stop.txt').write_text(after)
    if survivors:
        raise RuntimeError('owned PIDs survived termination: ' + str(survivors))
    return dict(stopped_pids=targets, remaining_pids=sorted(set(targets) & alive))


def process_memory(proc):
    """Sample only this run's exact process group, never all other matrix jobs."""
    text = subprocess.run(['ps', '-eo', 'pid=,ppid=,pgid=,rss=,args='], text=True,
                          stdout=subprocess.PIPE, check=True).stdout
    rows = []
    for line in text.splitlines():
        fields = line.split(None, 4)
        if len(fields) >= 4:
            rows.append(tuple(map(int, fields[:4])))
    owned = {proc.pid}
    while True:
        expanded = owned | {pid for pid, parent, group, _ in rows
                            if parent in owned or group == proc.pid}
        if expanded == owned:
            break
        owned = expanded
    return sum(rss for pid, _, _, rss in rows if pid in owned)


def executor_rss_kib():
    return next(int(line.split()[1]) for line in logs.lines(Path('/proc/self/status'))
                if line.startswith('VmRSS:'))


class DiskAdmission:
    def __init__(self, output, reserve=32 * 2**30, run_limit=2**40):
        self.output, self.reserve, self.run_limit = output, reserve, run_limit
        self.paused = threading.Event()

    def check(self, *paths):
        state = os.statvfs(self.output)
        free = state.f_bavail * state.f_frsize
        size = 0
        # Temporary SQLite directories can be retired between scandir/stat.
        # A disappearing entry consumes no disk; other I/O errors still fail.
        def walk_error(error):
            if not isinstance(error, FileNotFoundError):
                raise error
        for root in paths:
            for parent, dirs, files in os.walk(root, onerror=walk_error):
                for name in files:
                    try:
                        size += (Path(parent) / name).stat().st_size
                    except FileNotFoundError:
                        pass
        if size > self.run_limit:
            raise RuntimeError('ERROR_RESOURCE_SANITY: run_bytes=%d limit=%d' % (size, self.run_limit))
        if free < self.reserve:
            self.paused.set()
            raise RuntimeError('ERROR_RESOURCE_DISK: free=%d reserve=%d run_bytes=%d limit=%d' %
                               (free, self.reserve, size, self.run_limit))


def execute(item, args, output, guard):
    item = dict(item, **freeze_deadline(item, item['predicted_sec']))
    reserve = getattr(getattr(args, 'disk_guard', None), 'reserve', 32 * 2**30)
    item['disk_reserve_bytes'] = reserve if isinstance(reserve, int) else 32 * 2**30
    # Stable config/seed/build identity, distinct output/IPC/attempt namespace.
    run_id = 'p1-' + item['run_identity'][:20] + '-' + uuid.uuid4().hex[:10]
    log = output / 'runs' / run_id
    log.mkdir(parents=True)
    # Remote checkout names can exceed sockaddr_un with repository-local IPC.
    # Only ephemeral transport sockets use tmpfs; persistent records stay local.
    ipc = Path('/dev/shm') / ('p1-' + uuid.uuid4().hex[:24])
    ipc.mkdir(parents=True)
    env = environment(item, log, run_id, ipc)
    env['EP_CHECKER_PROGRESS'] = str(log / 'checker-progress.json')
    env['EP_CHECKER_CYCLE'] = str(log / 'checker-dependency-cycle.jsonl')
    env['EP_CHECKER_STATS'] = str(log / 'checker-stats.json')
    scratch = Path(getattr(args, 'scratch_root', output / 'scratch')) / run_id
    scratch.mkdir(parents=True)
    env.update(EP_CHECKER_SCRATCH_ROOT=str(scratch), SQLITE_TMPDIR=str(scratch), TMPDIR=str(scratch))
    env['EP_CHECKER_JOBS'] = str(getattr(args, 'checker_jobs', 1))
    env['EP_CHECKER_STALL_SEC'] = str(item['checker_tooling_stall_sec'])
    env['EP_CHECKER_DECODE_STALL_SEC'] = str(item.get('checker_decode_stall_sec', max(300, item['checker_tooling_stall_sec'])))
    nodes, sockets = topology(item['topo'])
    cmd = ['bash', 'tests/e2e/run_multi.sh', '--' + item['topo'], str(item['tc'])]
    record = dict(item, run_id=run_id, log_base=str(log), ipc_dir=str(ipc),
                  nodes=nodes, sockets=sockets, hostname=socket.gethostname(),
                  command=cmd, environment={key: value for key, value in env.items()
                                           if key not in os.environ or os.environ.get(key) != value},
                  status='RUNNING', verified=False, started=time.time())
    record['guest_output'] = str(ROOT / 'build/runs' / run_id / f'tc{item["tc"]}/m5out')
    # Once written, neither ticks nor the ETA calibrator can change this deadline.
    record['deadline_unix'] = record['started'] + item['timeout_sec']
    record['started_monotonic'] = time.monotonic()
    frozen.write_json(log / 'matrix_item.json', record)
    frozen.write_json(log / 'order_manifest.json', record)
    start = time.monotonic()
    proc = None
    peak_rss = 0
    try:
        guard.check(item['workload'])
        disk = getattr(args, 'disk_guard', None)
        if disk:
            disk.check(log, Path(record['guest_output']))
        with (log / 'runner.log').open('w') as stream:
            supervised = [sys.executable, str(ROOT / 'scripts/run_supervisor.py'), '--output', str(log), '--'] + cmd
            proc = subprocess.Popen(supervised, cwd=ROOT, env=env, stdout=stream,
                                    stderr=subprocess.STDOUT, start_new_session=True)
            # Resource polling does not renew either the frozen wall timeout or
            # run_multi's independent protocol-business watchdog.
            timed_out = False
            stage_clock = StageBudget(start, item)
            with (log / 'memory_samples.jsonl').open('w') as memory_stream:
                while True:
                    stage_clock.observe(log / 'stage_receipts.jsonl')
                    stage_clock.observe_drain(log)
                    # Stop admission/simulation, but let closed-evidence
                    # checkers finish. Their inactivity gate remains enabled.
                    if (getattr(args, 'stop_event', None) is not None and args.stop_event.is_set()
                            and stage_clock.phase not in ('checker', 'checker_admission')):
                        record.update(status='STOPPED', reason='stopped at genuine FAIL gate; no strict verdict',
                                      verified=False, exit_code=125)
                        frozen.write_json(log / 'primary-failure.json', record)
                        record.update(stop_process(proc, log))
                        code, timed_out = 125, False
                        break
                    remaining, timeout_kind = stage_clock.remaining(time.monotonic())
                    if remaining <= 0:
                        record.update(status='ERROR' if timeout_kind.startswith('ERROR(tooling)') else 'TIMEOUT', reason=timeout_kind, timeout_kind=timeout_kind,
                                      observation=stage_clock.snapshot(time.monotonic()),
                                      verified=False, exit_code=124)
                        frozen.write_json(log / 'primary-failure.json', record)
                        record.update(stop_process(proc, log))
                        code, timed_out = 124, True
                        break
                    try:
                        code = proc.wait(timeout=min(5, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        if disk:
                            disk.check(log, Path(record['guest_output']))
                        rss = process_memory(proc)
                        peak_rss = max(peak_rss, rss)
                        memory_stream.write(json.dumps(dict(time=time.time(), rss_kib=rss)) + '\n')
                        memory_stream.flush()
        verification = log / f'verify_tc{item["tc"]}.log'
        evidence = logs.verifier(verification, item['tc'])
        watchdog_path = log / f'watchdog_tc{item["tc"]}.json'
        watchdog = logs.small_json(watchdog_path) if watchdog_path.is_file() else {}
        watchdog_ok = watchdog.get('status') in ('PASS', 'PASS_WATCHDOG')
        copied_workload = ROOT / 'build/runs' / run_id / 'workload.elf'
        workload_ok = (copied_workload.is_file() and
                       frozen.sha256(copied_workload) == item['identity']['workload_sha256'])
        launch_ok = True
        if item['stage'] != 'regression':
            launch = logs.small_json(log / f'order_manifest_tc{item["tc"]}.json')
            fields = ('tc', 'variant', 'domain', 'rounds', 'seed', 'roles', 'threads',
                       'role_map', 'expected_cpus', 'expected_homes', 'setup_cpu', 'measurement_cpu',
                       'setup_cpu_model', 'measurement_cpu_model', 'final_cpu', 'final_cpu_model',
                       'switches_expected')
            launch_ok = all(str(launch.get(key)) == str(item[key]) for key in fields)
        if item['stage'] == 'regression':
            launch_fields = {}
            for line in logs.lines(log / 'launch_manifest.txt'):
                if line.startswith('[LLSC-LAUNCH]'):
                    launch_fields = dict(re.findall(r'(\w+)=([^\s]+)', line))
            launch_ok = (launch_fields.get('llsc_mode') == item['llsc_mode'] and
                         launch_fields.get('contract') == item['contract'] and
                         launch_fields.get('entry') == item['entry'])
        success = (code == 0 and evidence['passed'] and
                   watchdog_ok and workload_ok and launch_ok)
        reason = ('verified; clean shutdown; protocol watchdog PASS' if success else
                   (timeout_kind if timed_out else
                   'exit=' + str(code) + '; watchdog=' + str(watchdog.get('status', 'MISSING')) +
                   '; workload-hash=' + str(workload_ok) + '; launch-contract=' + str(launch_ok)))
        record.update(legacy.failure_metadata(log, item['tc'], timed_out))
        guard.check(item['workload'])
        record.update(status='PASS' if success else ('TIMEOUT' if timed_out else 'FAIL'),
                       reason=reason, exit_code=code, verified=success)
        if (timed_out and timeout_kind.startswith('ERROR(tooling)')) or evidence.get('tooling_error') or (
                stage_clock.phase == 'checker' and not evidence['passed'] and not evidence.get('failed')):
            termination = termination_kind(code)
            if any(any(name in event.get('cmd', '') for name in
                       ('verify.py', 'streaming_order_checker', 'check_streaming_order.py'))
                   for event in record.get('stop_events', [])):
                termination = 'terminated-externally'
            record.update(status='ERROR', verified=False, inconclusive=True,
                          reason=(timeout_kind if timed_out else evidence.get('tooling_error') or
                                  'ERROR(tooling): checker %s (exit=%s); inconclusive' %
                                  (termination, code)), checker_termination=termination)
        if str(watchdog.get('status', '')).startswith('FAIL_OBSERVATION_BACKLOG') or (
                timed_out and timeout_kind == 'EVIDENCE_DRAIN_TIMEOUT'):
            record.update(status='ERROR', verified=False, inconclusive=True,
                          reason='ERROR(tooling): evidence reader backlog; inconclusive')
        checker_stats = log / 'checker-stats.json'
        if checker_stats.exists():
            record['checker_stats'] = logs.small_json(checker_stats)
        if (log / 'resource-failure.json').exists():
            failure = logs.small_json(log / 'resource-failure.json')
            record.update(status='ERROR', verified=False, resource_result=failure['resource_result'],
                           reason=failure['reason'])
        if (log / 'primary-failure.json').exists():
            primary = logs.small_json(log / 'primary-failure.json')
            if primary.get('status') == 'STOPPED':
                record.update(status='STOPPED', verified=False, reason=primary['reason'])
    except Exception as error:
        record.update(status='ERROR', verified=False, reason=f'{type(error).__name__}: {error}', exit_code=125)
        if 'ERROR_RESOURCE_DISK' in str(error): record['resource_result'] = 'DISK'
        if 'ERROR_RESOURCE_SANITY' in str(error): record['resource_result'] = 'SANITY'
        frozen.write_json(log / 'primary-failure.json', record)
        if proc is not None and proc.poll() is None:
            record.update(stop_process(proc, log))
    record['elapsed_sec'] = round(time.monotonic() - start, 3)
    record['finished'] = time.time()
    memory = (list(log.glob('*memory*.json')) + list(log.glob('*memory*.log')) +
              list(log.glob('*memory*.jsonl')))
    record['memory_evidence'] = [str(p.relative_to(output)) for p in memory]
    record['peak_rss_kib'] = peak_rss
    if 'stage_clock' in locals():
        stage_clock.observe_drain(log)
        record['observation'] = stage_clock.snapshot(time.monotonic())
    # Actual stage clocks come from watchdog evidence, not tick deltas.
    if 'watchdog' in locals():
        record['watchdog_business'] = watchdog.get('business')
        record['phase_times'] = watchdog.get('phase_seconds', watchdog.get('phase_times', {}))
        record['first_protocol_failure'] = watchdog.get('status') if str(watchdog.get('status', '')).startswith('FAIL') else None
    receipts = log / 'stage_receipts.jsonl'
    if receipts.exists():
        stages, durations, previous, count = [], {}, None, 0
        try:
            for line in logs.lines(receipts):
                stage = json.loads(line)
                count += 1
                if len(stages) < 128:
                    stages.append(stage)
                if previous:
                    name = previous['phase']
                    if name not in durations and len(durations) >= 128:
                        raise ValueError('too many distinct stage phases')
                    durations[name] = durations.get(name, 0) + stage['monotonic'] - previous['monotonic']
                previous = stage
            if previous:
                name = previous['phase']
                durations[name] = durations.get(name, 0) + time.monotonic() - previous['monotonic']
            record.update(stage_receipts=stages, stage_receipt_count=count, stage_durations=durations)
        except (OSError, ValueError, KeyError) as error:
            record.update(status='ERROR', verified=False, reason='invalid stage receipts: ' + str(error))
    if item['stage'] != 'regression' and item['tc'] in range(256, 260):
        try:
            aggregate_litmus(record)
            if record['status'] == 'PASS' and record['litmus_observed_iterations'] != item['rounds']:
                record.update(status='FAIL', verified=False,
                              reason='archived litmus distribution has missing/extra iterations')
        except (OSError, ValueError) as error:
            record.update(status='ERROR', verified=False, reason='cannot archive litmus distribution: ' + str(error))
    frozen.write_json(log / 'result.json', record)
    if getattr(args, 'stop_on_fail', False) and record['status'] == 'FAIL':
        args.stop_event.set()  # stop admission before potentially large archival
    if getattr(args, 'archive_logs', False):
        try:
            archive_run(record)
        except (OSError, RuntimeError, subprocess.SubprocessError) as error:
            record['archive_error'] = str(error)  # never replace the verified verdict
        frozen.write_json(log / ('verdict.json' if record.get('retention_policy') else 'result.json'), record)
    return record


class StageBudget:
    """Service, actual in-sim drain, reader backlog and verifier are separate.

    Observation grows only on measured responsibility retirement, with a frozen
    maximum; increasing tick/file bytes cannot renew a protocol deadline.
    """
    def __init__(self, start, item):
        self.start, self.item = start, item
        self.phase, self.entered = 'simulation', start
        self.receipt_count = 0
        self.observation_entered = None
        self.observation_closed = None
        self.drain = {}
        self.initial_work = None
        self.last_progress = None
        self.retired = 0
        self.observation_budget = item.get('observation_timeout_sec', 600)
        self.checker_watch = None

    def observe(self, path):
        if not path.exists(): return
        for index, line in enumerate(logs.lines(path), 1):
            if index <= self.receipt_count: continue
            event = json.loads(line)
            self.receipt_count = index
            phase = event['phase']
            mapped = ('checker' if phase in ('checker_begin', 'checker_end') else
                      'checker_admission' if phase == 'checker_admission' else
                      'evidence_drain' if phase == 'endpoints_closed' else
                      'observation' if phase == 'guest_done' else 'simulation')
            if phase == 'endpoints_closed': self.observation_closed = event['monotonic']
            if mapped == 'observation' and self.observation_entered is not None: continue
            if mapped != self.phase:
                self.phase, self.entered = mapped, event['monotonic']
                if mapped == 'observation': self.observation_entered = self.entered

    def observe_drain(self, root):
        if self.checker_watch is None:
            self.checker_watch = CheckerWatchdog(root, self.item.get('checker_tooling_stall_sec', 120),
                                                self.item.get('checker_decode_stall_sec'))
        self.checker_watch.observe()
        path = root / 'checker-progress.json'
        if path.exists():
            self.checker_progress = logs.small_json(path).get('monotonic', self.entered)
        for path in root.glob('observation-node*.json'):
            e = logs.small_json(path)
            old = self.drain.get(str(e['node']))
            if old and e['retired'] > old['retired']:
                self.last_progress = e['monotonic']
            self.drain[str(e['node'])] = e
        nodes = topology(self.item['topo'])[0] if 'topo' in self.item else 0
        if nodes and len(self.drain) == nodes:
            entered = max(e['guest_done'] for e in self.drain.values())
            self.observation_entered = entered
            if self.phase == 'simulation': self.phase, self.entered = 'observation', entered
            self.initial_work = sum(e['initial_pending'] for e in self.drain.values())
            self.retired = sum(e['retired'] for e in self.drain.values())
            pending = sum(e['pending'] for e in self.drain.values())
            elapsed = max(0, max(e['monotonic'] for e in self.drain.values()) - entered)
            if self.retired and elapsed > 0:
                estimate = elapsed + 2 * pending * elapsed / self.retired + 30
                self.observation_budget = min(self.item.get('observation_max_sec', 1200),
                    max(self.observation_budget, estimate))

    def snapshot(self, now):
        return dict(definition='guest_done -> endpoints_closed (in-sim responsibility drain)',
            budget_sec=self.observation_budget, maximum_sec=self.item.get('observation_max_sec', 1200),
            initial_work=self.initial_work, retired=self.retired, nodes=self.drain,
            guest_done_monotonic=self.observation_entered, endpoints_closed_monotonic=self.observation_closed,
            progressing_at_deadline=self.last_progress is not None and now - self.last_progress <= 120,
            last_responsibility_retirement=self.last_progress)

    def remaining(self, now):
        if self.phase == 'checker_admission':
            return 86400 - (now - self.entered), 'ERROR(tooling): checker admission stalled; inconclusive'
        if self.phase == 'checker':
            # EOF checker has no DUT wall-clock deadline. Only missing tooling
            # progress can stop it, and the caller MUST classify that as ERROR.
            last = max(self.entered, getattr(self, 'checker_progress', self.entered))
            remaining = (self.checker_watch.remaining(now, last) if self.checker_watch else
                         self.item.get('checker_tooling_stall_sec', 120) - (now - last))
            return remaining, 'ERROR(tooling): checker progress stalled; inconclusive'
        kind = {'simulation': 'SIMULATION_TIMEOUT', 'observation': 'OBSERVATION_TIMEOUT',
                'evidence_drain': 'EVIDENCE_DRAIN_TIMEOUT'}[self.phase]
        budget = self.item.get(self.phase + '_timeout_sec', self.item['timeout_sec'])
        if self.phase == 'observation': budget = self.observation_budget
        remaining = budget - (now - self.entered)
        # Sum of the frozen stage budgets is the immutable overall upper bound.
        total = (self.item.get('simulation_timeout_sec', self.item['timeout_sec']) +
                 self.item.get('observation_max_sec', self.item.get('observation_timeout_sec', 0)) +
                  self.item.get('evidence_drain_timeout_sec', 0))
        return min(remaining, total - (now - self.start)), kind


def aggregate_litmus(record):
    """Retain raw logs and archive the per-run result distribution separately."""
    counts = {}
    for path in sorted(Path(record['guest_output']).glob('node*/simout_n*')):
        if path.is_file():
            for line in logs.lines(path):
                if '[LITMUS-RESULT]' not in line:
                    continue
                values = dict(re.findall(r'([a-z]+)=([^\s]+)', line))
                names = 'abcd' if record['tc'] == 259 else 'ab'
                if all(name in values for name in names):
                    outcome = ','.join(values[name] for name in names)
                    counts[outcome] = counts.get(outcome, 0) + 1
    record['litmus_distribution'] = counts
    record['litmus_observed_iterations'] = sum(counts.values())


def blocked(item, dependencies, reason='failed prerequisite'):
    return dict(item, status='BLOCKED', reason=reason, blocked_by=dependencies,
                verified=False, exit_code=None, elapsed_sec=0)


def schedule(manifest, args, output, guard, carried=None, telemetry=None):
    """LPT + first-fit backfill across all eight shards in one shared pool."""
    results = dict(carried or {})
    pending = [dict(item) for item in manifest if item['item_id'] not in results]
    for item in pending:
        item['concurrency_slots'] = args.slots
    if output is not None and not hasattr(args, 'disk_guard'):
        args.disk_guard = DiskAdmission(output)
    clusters, regressions = dependency_index(manifest)
    used_slots = used_ram = 0
    active = {}
    samples = {}
    for row in results.values():
        if row['stage'] == 'short' and row['status'] == 'PASS':
            key = budget_profile(row)
            slope = max(0, row.get('elapsed_sec', 0) - STARTUP[row['topo']]) / work_units(row)['total']
            samples[key] = max(samples.get(key, 0), slope)
    last_sample = time.monotonic()
    stats = dict(peak_slots=0, peak_ram_gib=0, peak_jobs=0, slot_seconds=0,
                 ram_gib_seconds=0, started=0, logical_shards=8, peak_run_rss_kib=0,
                 per_topology_peak_rss_kib=dict.fromkeys(TOPOS, 0))
    schedule_start = time.monotonic()
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        while pending or active:
            if getattr(args, 'stop_event', None) is not None and args.stop_event.is_set():
                for item in pending:
                    row = dict(item, status='NOT_RUN', verified=False,
                               reason='not launched after genuine FAIL gate', elapsed_sec=0)
                    results[item['item_id']] = row
                    yield row
                pending.clear()
            now = time.monotonic()
            stats['slot_seconds'] += used_slots * (now - last_sample)
            stats['ram_gib_seconds'] += used_ram * (now - last_sample)
            last_sample = now
            ready = []
            for item in list(pending):
                state, deps = dependency_state(item, clusters, regressions, results)
                if state == 'BLOCKED':
                    row = blocked(item, deps)
                    results[item['item_id']] = row
                    pending.remove(item)
                    yield row
                elif state == 'READY':
                    ready.append(item)
            # A calibration only affects NOT-YET-STARTED work. Startup is kept
            # explicit; one 1k short run is not falsely called a measured slope.
            for item in ready:
                sample = samples.get(budget_profile(item))
                if sample and item['stage'] == 'formal':
                    item['budget_calibration'] = dict(sec_per_unit=sample,
                        source='same-profile-short-work-units-upper-slope')
                    item.update(freeze_deadline(item))
            ready.sort(key=lambda i: (-i['predicted_sec'], i['shard'], i['item_id']))
            for item in ready:
                disk = getattr(args, 'disk_guard', None)
                if disk:
                    try:
                        disk.check()
                    except RuntimeError:
                        pass
                    if disk.paused.is_set():
                        row = blocked(item, [], 'ERROR_RESOURCE_DISK: admission paused')
                        results[item['item_id']] = row
                        pending.remove(item)
                        yield row
                        continue
                if len(active) >= args.jobs:
                    break
                executor_ram = executor_rss_kib() / 2**20
                stats['peak_executor_rss_kib'] = max(stats.get('peak_executor_rss_kib', 0), executor_ram * 2**20)
                if used_slots + item['slots'] > args.slots or used_ram + item['ram_gib'] + executor_ram > args.ram_gib:
                    continue
                future = pool.submit(execute, item, args, output, guard)
                active[future] = item
                pending.remove(item)
                used_slots += item['slots']
                used_ram += item['ram_gib']
                stats['started'] += 1
                stats['peak_slots'] = max(stats['peak_slots'], used_slots)
                stats['peak_ram_gib'] = max(stats['peak_ram_gib'], used_ram)
                stats['peak_jobs'] = max(stats['peak_jobs'], len(active))
            if telemetry:
                now = time.monotonic()
                remaining_slot_seconds = sum(i['slots'] * i['predicted_sec'] for i in pending)
                # Both service slots and RAM bound this planning ETA. All
                # predictions remain labelled estimates, never measured claims.
                remaining_ram_seconds = sum(i['ram_gib'] * i['predicted_sec'] for i in pending)
                longest = max((i['predicted_sec'] for i in pending), default=0)
                eta = max(remaining_slot_seconds / args.slots / .8,
                          remaining_ram_seconds / args.ram_gib / .8, longest)
                telemetry(dict(stats, used_slots=used_slots, used_ram_gib=used_ram,
                               active=[i['item_id'] for i in active.values()], pending=len(pending),
                               elapsed_sec=now - schedule_start,
                               estimated_remaining_sec=eta, estimate_effective_utilization=.8,
                               measured_slot_utilization=stats['slot_seconds'] /
                               max(.001, (now - schedule_start) * args.slots),
                               predicted_remaining_slot_seconds=remaining_slot_seconds))
            if not active:
                if pending:
                    raise ValueError('no ready item fits slot/RAM budget, or incomplete dependency DAG')
                break
            done, _ = concurrent.futures.wait(active, timeout=5,
                return_when=concurrent.futures.FIRST_COMPLETED)
            now = time.monotonic()
            stats['slot_seconds'] += used_slots * (now - last_sample)
            stats['ram_gib_seconds'] += used_ram * (now - last_sample)
            last_sample = now
            for future in done:
                item = active.pop(future)
                used_slots -= item['slots']
                used_ram -= item['ram_gib']
                try:
                    row = future.result()
                except Exception as error:
                    row = dict(item, status='ERROR', verified=False, exit_code=125,
                               reason=f'{type(error).__name__}: {error}', elapsed_sec=0)
                results[item['item_id']] = row
                if getattr(args, 'stop_on_fail', False) and row['status'] == 'FAIL':
                    args.stop_event.set()
                peak_rss = row.get('peak_rss_kib', 0)
                stats['peak_run_rss_kib'] = max(stats['peak_run_rss_kib'], peak_rss)
                peaks = stats['per_topology_peak_rss_kib']
                peaks[item['topo']] = max(peaks[item['topo']], peak_rss)
                if item['stage'] == 'short' and row['status'] == 'PASS':
                    key = budget_profile(item)
                    slope = max(0, row['elapsed_sec'] - STARTUP[item['topo']]) / work_units(item)['total']
                    samples[key] = max(samples.get(key, 0), slope)
                yield row
    if telemetry:
        elapsed = time.monotonic() - schedule_start
        telemetry(dict(stats, used_slots=0, used_ram_gib=0, active=[], pending=0,
                       elapsed_sec=elapsed, estimated_remaining_sec=0,
                       measured_slot_utilization=stats['slot_seconds'] / max(.001, elapsed * args.slots)))


def persist(output, manifest, results, plan):
    rows = [results.get(item['item_id'], dict(item, status='PENDING', verified=False)) for item in manifest]
    counts = {state: sum(row['status'] == state for row in rows) for state in FINAL_STATES + ('PENDING',)}
    complete = (len(manifest) == 3072 and counts['PASS'] == len(manifest) and
                plan.get('final_hash_check') == 'PASS' and plan.get('gates_pass') is True)
    summary = dict(total=len(manifest), counts=counts, status='PASS' if complete else
                   ('FAIL' if any(counts[s] for s in FINAL_STATES[1:]) or
                    plan.get('final_hash_check') == 'FAIL' else 'PENDING'),
                   phase1_complete=complete, plan=plan,
                   failing_set=[dict(item_id=r['item_id'], status=r['status'], reason=r.get('reason'))
                                for r in rows if r['status'] in FINAL_STATES[1:]])
    frozen.write_json(output / 'results.json', rows)
    frozen.write_json(output / 'summary.json', summary)
    litmus = [row for row in rows if row.get('litmus_distribution') is not None]
    frozen.write_json(output / 'litmus-distributions.json',
                      dict(planned_formal_iterations=180000000,
                           verified_formal_iterations=sum(row.get('litmus_observed_iterations', 0)
                               for row in litmus if row['stage'] == 'formal' and row['status'] == 'PASS'),
                           runs=[dict(item_id=row['item_id'], stage=row['stage'], status=row['status'],
                                      counts=row['litmus_distribution']) for row in litmus]))
    columns = ('item_id', 'config_id', 'stage', 'cluster', 'topo', 'tc', 'arm', 'variant',
               'monitor', 'domain', 'seed', 'threads', 'rounds', 'shard', 'run_identity',
               'status', 'reason', 'verified', 'exit_code', 'elapsed_sec', 'timeout_sec', 'log_base')
    temp = output / 'results.csv.tmp'
    with temp.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(rows)
    temp.replace(output / 'results.csv')
    return summary


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True, help='new/empty repo-local output directory')
    p.add_argument('--slots', type=int, default=384)
    p.add_argument('--ram-gib', type=int, help='RAM cap, also clamped to 80%% of host/cgroup available RAM')
    p.add_argument('--jobs', type=int, default=76, help='optional concurrent-run cap (default 76)')
    p.add_argument('--epoch', type=Path, default=ROOT / 'build/m1/epoch.json')
    p.add_argument('--resume', type=Path, help='previous full DAG; exact identified PASS only')
    p.add_argument('--dry-run', action='store_true', help='write full unlaunched plan; requires frozen epoch')
    return p


def main():
    p = parser()
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('Docker ubcc-dev:ubuntu20.04 required; no host fallback')
    try:
        if args.jobs < 1 or args.slots < 1 or (args.ram_gib is not None and args.ram_gib < 1):
            raise ValueError('jobs, slots and RAM cap must be positive')
        requested_ram = args.ram_gib
        allowed_ram = legacy.available_ram_gib()
        args.ram_gib = min(requested_ram, allowed_ram) if requested_ram is not None else allowed_ram
        requested_slots = args.slots
        cpu_count = len(os.sched_getaffinity(0)) if hasattr(os, 'sched_getaffinity') else os.cpu_count()
        if args.slots > max(0, cpu_count - 16):
            raise ValueError(f'--slots {args.slots} exceeds available CPUs minus 16 ({cpu_count - 16})')
        output = frozen.repo_path(args.output)
        if args.resume:
            source = frozen.repo_path(args.resume)
            if output == source or source in output.parents:
                raise ValueError('resume output must be a new directory outside the source output')
        if output.exists() and any(output.iterdir()):
            raise ValueError('output directory must be new/empty')
        # Failed build gates still produce the complete explicit blocked DAG.
        epoch = frozen.load_epoch(args.epoch, require_pass=False)
        manifest = bind_identity(expand(), epoch)
        if any(i['slots'] > args.slots or i['ram_gib'] > args.ram_gib for i in manifest):
            raise ValueError('budget cannot fit every topology (requires >=17 slots and >=24 GiB)')
        gate_pass = epoch['status'] == 'PASS' and all(
            epoch['gates'].get(name, {}).get('status') == 'PASS'
            for name in frozen.REQUIRED_GATES + ('source_unchanged',))
        results = resume_passes(args.resume, manifest) if args.resume else {}
        # A PASS receipt cannot override a failed current reference/model gate.
        if not gate_pass:
            results = {i['item_id']: blocked(i, ['build/reference/checker/model'],
                                            'unified build epoch gates failed') for i in manifest}
        output.mkdir(parents=True, exist_ok=True)
        frozen.write_json(output / 'manifest.json', manifest)
        frozen.write_json(output / 'configurations.json', configurations())
        frozen.write_json(output / 'build.json', epoch)
        plan = dict(total=3072, configurations=504, short=504, formal=2520, regression=48,
                    formal_litmus_runs=1800, formal_litmus_iterations=180000000,
                    slots=args.slots, requested_slots=requested_slots, reserved_cpus=16,
                    ram_gib=args.ram_gib, requested_ram_gib=requested_ram,
                    available_ram_80_percent_gib=allowed_ram, jobs=args.jobs, logical_shards=8,
                    shard_policy='hash(config_id,seed)%8, one shared pool',
                    carried_pass=sum(r['status'] == 'PASS' for r in results.values()),
                    epoch_sha256=epoch['epoch_sha256'], gates_pass=gate_pass,
                    planned_main_path_hours=26, planned_machine_window_hours=36,
                    extra_build_epochs=epoch.get('metadata', {}).get('extra_build_epochs', 0),
                    started=time.time(), final_hash_check='PENDING')
        frozen.write_json(output / 'plan.json', plan)
        persist(output, manifest, results, plan)
        print(f'Phase1 configs=504 runs=3072 slots={args.slots} RAM={args.ram_gib}GiB '
              f'jobs={args.jobs} carried-PASS={plan["carried_pass"]}', flush=True)
        if args.dry_run:
            return 0 if gate_pass else 1
        guard = frozen.FrozenArtifacts(epoch)
        telemetry = lambda stats: frozen.write_json(output / 'scheduler.json', stats)
        if gate_pass:
            for row in schedule(manifest, args, output, guard, results, telemetry):
                results[row['item_id']] = row
                # Individual receipts survive interruptions even if aggregates lag.
                if row['status'] == 'BLOCKED':
                    frozen.write_json(output / 'blocked' / (row['item_id'] + '.json'), row)
                persist(output, manifest, results, plan)
                print(f'[{len(results)}/3072] {row["status"]} {row["item_id"]}', flush=True)
        try:
            frozen.verify_epoch(epoch)
            plan['final_hash_check'] = 'PASS'
        except (ValueError, OSError) as error:
            plan['final_hash_check'] = 'FAIL'
            plan['final_hash_error'] = str(error)
        plan['finished'] = time.time()
        plan['actual_elapsed_sec'] = plan['finished'] - plan['started']
        scheduler_state = output / 'scheduler.json'
        if scheduler_state.is_file():
            plan['resources'] = json.loads(scheduler_state.read_text())
        frozen.write_json(output / 'plan.json', plan)
        summary = persist(output, manifest, results, plan)
        print(json.dumps(summary, indent=2), flush=True)
        return 0 if summary['phase1_complete'] else 1
    except (ValueError, OSError, KeyError, json.JSONDecodeError) as error:
        p.error(str(error))


if __name__ == '__main__':
    sys.exit(main())
