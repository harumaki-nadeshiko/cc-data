#!/usr/bin/env python3
"""Full-609 UBCC campaign with weighted core-budget admission.

Only the 359 UBCC items are executable. The 250 HA/TC254 items stay BLOCKED.
Every previously authenticated PASS is carried unchanged; the remaining
not-PASS UBCC items are executed with the same streaming verifier, watchdog,
evidence closure and retention policy as the historical full609 runner.

Admission is a measured-core budget, not a fixed job count.  Each active item
reserves its measured simulation cores (gem5 + ubio + networksim + supervisor)
plus one streaming-checker core.  A job is admitted only while

    running_weight + weight(item) <= --cores

The sampler reads the container cgroup's own cpu.stat and per-run CPU deltas,
then recalibrates topology weights with a bounded EMA.  This keeps the actual
cgroup busy cores near the budget instead of relying on `--jobs`.
"""
import argparse
import concurrent.futures
import csv
import json
import math
import os
import re
import sys
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

import archive_run_logs as archive
import phase1_artifacts as frozen
import run_full609_streaming as streaming
import run_tc264_truncated_rerun as closed
from closed_evidence import disk_directory

STATES = streaming.STATES
EXPECTED = streaming.EXPECTED
PRIOR_WEIGHTS = {'2n1s': 4.20, '2n2s': 5.69, '8n1s': 13.52}
CHECKER_WEIGHT = 1.0
WEIGHT_FLOOR_FACTOR = 0.60
WEIGHT_CEIL_FACTOR = 2.00
TOPOS = ('2n1s', '2n2s', '8n1s')
BLOCKED_REASONS = {
    'ha-vi': 'UBCC-only full609; HA arm out of scope, not executed',
    None: 'TC254 lifecycle workload/launch contract not implemented',
}
RUN_ID_RE = re.compile(r'(?:/build/runs/|/runs/|--output[= ]\S*/runs/)(p1-[0-9a-f]{20,32}(?:-[0-9a-f]{8,12})?)')
RUN_ID_VALUE_RE = re.compile(r'p1-[0-9a-f]{20,32}(?:-[0-9a-f]{8,12})?')
NODE_RE = re.compile(r'--num-nodes=(\d+)')
SOCKET_RE = re.compile(r'--num-sockets=(\d+)')
TOPO_ARG_RE = re.compile(r'--(2n1s|2n2s|8n1s)\b')
TOPO_FILE_RE = re.compile(r'topo\.json\s+(\d+)\s+(\d+)')


def counts(rows, field='status'):
    c = Counter(r.get(field, r['status']) for r in rows)
    return {s: c[s] for s in STATES}


def clamp(value, low, high):
    return max(low, min(high, value))


def topology_of_run(cmd):
    match = TOPO_ARG_RE.search(cmd)
    if match:
        return match.group(1)
    nodes, sockets = NODE_RE.search(cmd), SOCKET_RE.search(cmd)
    if nodes and sockets:
        value = '%sn%ss' % (nodes.group(1), sockets.group(1))
        if value in TOPOS:
            return value
    match = TOPO_FILE_RE.search(cmd)
    if match:
        value = '%sn%ss' % (match.group(1), match.group(2))
        if value in TOPOS:
            return value
    return None


def role_of(cmd):
    if ('streaming_order_checker' in cmd or '/verify.py' in cmd or 'verify.py ' in cmd
            or 'checker_admission.py' in cmd or 'check_closed' in cmd
            or 'check_streaming_order' in cmd or 'bounded_logs' in cmd):
        return 'checker'
    if '/gem5.opt' in cmd or 'gem5.opt ' in cmd:
        return 'gem5'
    if '/ubio ' in cmd or cmd.endswith('/ubio') or ' /ubio ' in cmd:
        return 'ubio'
    if '/networksim ' in cmd or 'networksim ' in cmd:
        return 'networksim'
    if 'run_supervisor.py' in cmd:
        return 'supervisor'
    if 'protocol_watchdog.py' in cmd:
        return 'watchdog'
    if 'protocol_log_sink.py' in cmd:
        return 'log_sink'
    return 'other'


SIM_ROLES = ('gem5', 'ubio', 'networksim', 'supervisor', 'watchdog', 'log_sink')


class CoreAccounting:
    """Bounded EMA weights and the shared running-weight gauge."""

    def __init__(self, cores, initial=None, alpha=0.05, global_alpha=0.02):
        self.cores = float(cores)
        self.priors = dict(PRIOR_WEIGHTS)
        self.weights = {k: float((initial or {}).get(k, v)) for k, v in self.priors.items()}
        self.alpha = float(alpha)
        self.global_alpha = float(global_alpha)
        # Fixed unmodelled-overhead margin, slowly recalibrated against the
        # cgroup busy cores / measured per-process demand ratio.
        self.global_scale = 1.06
        self.running_weight = 0.0
        self.latest_busy = 0.0
        self.latest_throttled_frac = 0.0
        self.lock = threading.Lock()
        self.updates = 0

    def weight(self, item):
        with self.lock:
            base = self.weights.get(item['topo'], self.priors.get(item['topo'], 1.0))
            return max(0.10, (base + CHECKER_WEIGHT) * self.global_scale)

    def set_running_weight(self, value):
        with self.lock:
            self.running_weight = max(0.0, float(value))

    def observe(self, per_topo, busy, throttled_frac, demand=0.0):
        """per_topo: topology -> list of measured simulation cores."""
        with self.lock:
            self.latest_busy = float(busy)
            self.latest_throttled_frac = float(throttled_frac)
            for topo, values in per_topo.items():
                if topo not in self.priors or not values:
                    continue
                measured = sum(values) / float(len(values))
                if measured <= 0.05:
                    continue
                old = self.weights[topo]
                new = (1.0 - self.alpha) * old + self.alpha * measured
                self.weights[topo] = clamp(new, self.priors[topo] * WEIGHT_FLOOR_FACTOR,
                                           self.priors[topo] * WEIGHT_CEIL_FACTOR)
            self.updates += 1
            # Recalibrate only the unmodelled cgroup/accounting overhead.  The
            # denominator is measured per-process demand, never running_weight,
            # so a transient full pool cannot drive this term without bound.
            if demand > 0.5 and busy > 0:
                ratio = clamp(busy / demand, 0.85, 1.30)
                self.global_scale = clamp((1.0 - self.global_alpha) * self.global_scale
                                          + self.global_alpha * ratio, 0.95, 1.20)

    def snapshot(self):
        with self.lock:
            return dict(weights={k: round(v, 4) for k, v in self.weights.items()},
                        prior_weights=self.priors, checker_weight=CHECKER_WEIGHT,
                        overhead_margin=round(self.global_scale, 5),
                        global_scale=round(self.global_scale, 5),
                        running_weight=round(self.running_weight, 3),
                        latest_busy_cores=round(self.latest_busy, 3),
                        updates=self.updates)


class BudgetMonitor:
    """Sample cgroup busy cores, then attribute them to exact run ids/topos."""

    def __init__(self, output, args):
        self.output, self.args = Path(output), args
        self.stop = threading.Event()
        self.accounting = args.accounting
        self.last = time.monotonic()
        self.previous = {}
        self.previous_cgroup = None
        self.cgroup_path, self.usage_key = self.cgroup_source()
        self.hz = os.sysconf('SC_CLK_TCK')
        self.progress_seen = {}
        self.peaks = dict(peak_busy_cores=0.0, peak_sim_cores=0.0,
                          peak_checker_cores=0.0, peak_active_jobs=0,
                          peak_running_weight=0.0, peak_processes=0,
                          peak_output_bytes=0, peak_filesystem_used_bytes=0,
                          busy_core_seconds=0.0, sampled_seconds=0.0)
        self.sample_count = 0

    def bridge_checker_progress(self):
        """Compatibility bridge for old helpers; fixed helpers publish directly.

        The native streaming checker writes its counters to streaming/progress.json.
        The scheduler's checker clock reads checker-progress.json; this bridge is
        tooling telemetry only and never fabricates tick/RSS progress.
        """
        runs = self.output / 'runs'
        if not runs.is_dir():
            return
        for path in runs.glob('*/streaming/progress.json'):
            try:
                native = json.loads(path.read_text())
                if 'monotonic' in native:
                    continue  # fixed native helper publishes the shared path itself
                counters = tuple(native.get(k, 0) for k in
                                 ('decoded_bytes', 'input_bytes', 'events', 'fences', 'members', 'spills'))
                key = str(path)
                if self.progress_seen.get(key) == counters:
                    continue
                self.progress_seen[key] = counters
                target = path.parent.parent / 'checker-progress.json'
                row = dict(phase='streaming-native-counter-bridge',
                           count=native.get('events', 0), monotonic=time.monotonic(),
                           native=native, source=str(path),
                           rule='renew only when native counters change; no tick/RSS heartbeat')
                frozen.write_json(target, row)
            except (OSError, ValueError, TypeError, KeyError):
                continue

    @staticmethod
    def cgroup_source():
        v2 = Path('/sys/fs/cgroup/cpu.stat')
        if v2.is_file():
            return v2, 'usage_usec'
        for name in ('/sys/fs/cgroup/cpuacct/cpuacct.usage',
                     '/sys/fs/cgroup/cpu,cpuacct/cpuacct.usage'):
            path = Path(name)
            if path.is_file():
                return path, 'usage_ns'
        return None, None

    def cgroup_state(self):
        if self.cgroup_path is None:
            return 0.0, 0, 0
        text = self.cgroup_path.read_text()
        if self.usage_key == 'usage_usec':
            values = dict(line.split() for line in text.splitlines() if len(line.split()) == 2)
            return (int(values.get('usage_usec', 0)) / 1e6,
                    int(values.get('nr_throttled', 0)),
                    int(values.get('throttled_usec', 0)))
        return int(text.strip()) / 1e9, 0, 0

    @staticmethod
    def tree_bytes(base):
        total = 0
        def ignore(error):
            return None
        for parent, dirs, files in os.walk(base, onerror=ignore):
            for name in files:
                path = Path(parent) / name
                try:
                    if not path.is_symlink():
                        total += path.lstat().st_size
                except OSError:
                    continue
        return total

    def sample(self):
        self.bridge_checker_progress()
        now = time.monotonic()
        dt = max(1e-3, now - self.last)
        usage, nr_throttled, throttled_usec = self.cgroup_state()
        if self.previous_cgroup is None:
            busy = 0.0
            throttled_delta = 0
        else:
            busy = max(0.0, usage - self.previous_cgroup) / dt
            throttled_delta = max(0, throttled_usec - self.previous_throttled_usec)
        throttled_frac = throttled_delta / (dt * 1e6)
        rows = {}
        parent = {}
        env_run = {}
        for root in Path('/proc').iterdir():
            if not root.name.isdigit():
                continue
            try:
                argv = (root / 'cmdline').read_bytes().split(b'\0')
                cmd = argv[0].decode(errors='replace') + ' ' + ' '.join(
                    a.decode(errors='replace') for a in argv[1:] if a)
                stat = (root / 'stat').read_text().rsplit(')', 1)[1].split()
                ticks = int(stat[11]) + int(stat[12])
                birth = int(stat[19])
                ppid = int(stat[1])
                environ = (root / 'environ').read_bytes().split(b'\0')
            except (OSError, ValueError, IndexError):
                continue
            pid = int(root.name)
            key = (pid, birth)
            rows[key] = (ticks, cmd)
            parent[pid] = ppid
            for entry in environ:
                if entry.startswith(b'E2E_RUN_ID='):
                    value = entry.split(b'=', 1)[1].decode(errors='replace')
                    if RUN_ID_VALUE_RE.fullmatch(value):
                        env_run[pid] = value
                    break

        direct = dict(env_run)
        for key, (_, cmd) in rows.items():
            match = RUN_ID_RE.search(cmd)
            if match:
                direct.setdefault(key[0], match.group(1))

        def run_of(pid):
            seen = set()
            while pid and pid not in seen:
                if pid in direct:
                    return direct[pid]
                seen.add(pid)
                pid = parent.get(pid, 0)
            return None

        role_cores = Counter()
        role_counts = Counter()
        run_cores = defaultdict(float)
        run_topo = {}
        run_roles = defaultdict(Counter)
        checker_runs = set()
        for key, (ticks, cmd) in rows.items():
            pid = key[0]
            role = role_of(cmd)
            delta = max(0, ticks - self.previous.get(key, ticks))
            cores = delta / self.hz / dt
            role_cores[role] += cores
            role_counts[role] += 1
            run_id = run_of(pid)
            if not run_id:
                continue
            run_cores[run_id] += cores
            run_roles[run_id][role] += cores
            if role == 'checker':
                checker_runs.add(run_id)
            topo = topology_of_run(cmd)
            if topo and run_id not in run_topo:
                run_topo[run_id] = topo

        per_topo = defaultdict(list)
        observed_runs = []
        for run_id, cores in run_cores.items():
            topo = run_topo.get(run_id)
            if not topo or run_id in checker_runs:
                continue
            sim_cores = sum(v for role, v in run_roles[run_id].items() if role in SIM_ROLES)
            if sim_cores <= 0.05:
                continue
            per_topo[topo].append(sim_cores)
            observed_runs.append(dict(run_id=run_id, topo=topo,
                                      sim_cores=round(sim_cores, 3),
                                      roles={k: round(v, 3) for k, v in run_roles[run_id].items()}))
        sim_cores = sum(sum(v) for v in per_topo.values())
        checker_cores = sum(v for role, v in role_cores.items() if role == 'checker')
        demand = sim_cores + checker_cores
        self.accounting.set_running_weight(self.args.running_weight)
        self.accounting.observe(per_topo, busy, throttled_frac, demand)
        snapshot = self.accounting.snapshot()

        state = os.statvfs(self.output)
        used = (state.f_blocks - state.f_bfree) * state.f_frsize
        if self.sample_count % 6 == 0:
            output_bytes = 0
            for base in (self.output, frozen.ROOT / 'build/runs'):
                output_bytes += self.tree_bytes(base)
            self.peaks['latest_output_bytes'] = output_bytes
        output_bytes = self.peaks.get('latest_output_bytes', 0)

        row = dict(unix=time.time(), monotonic=now, interval_sec=dt,
                   busy_cores=busy, container_busy_cores=sum(role_cores.values()),
                   role_busy_cores={k: round(v, 3) for k, v in role_cores.items()},
                   role_process_counts=dict(role_counts),
                   sim_cores_by_topo={k: round(sum(v), 3) for k, v in per_topo.items()},
                   observed_run_count=len(observed_runs),
                   observed_runs=observed_runs[:256],
                   load=list(os.getloadavg()),
                   output_bytes=output_bytes,
                   filesystem_used_bytes=used,
                   filesystem_available_bytes=state.f_bavail * state.f_frsize,
                   cores_budget=self.args.cores,
                   running_weight=round(self.args.running_weight, 3),
                   active_jobs=self.args.running_jobs,
                   nr_throttled=nr_throttled, throttled_frac=round(throttled_frac, 6),
                   accounting=snapshot)
        self.peaks['peak_busy_cores'] = max(self.peaks['peak_busy_cores'], busy)
        self.peaks['peak_sim_cores'] = max(self.peaks['peak_sim_cores'], sim_cores)
        self.peaks['peak_checker_cores'] = max(self.peaks['peak_checker_cores'], checker_cores)
        self.peaks['peak_active_jobs'] = max(self.peaks['peak_active_jobs'], self.args.running_jobs)
        self.peaks['peak_running_weight'] = max(self.peaks['peak_running_weight'],
                                                self.args.running_weight)
        self.peaks['peak_processes'] = max(self.peaks['peak_processes'], len(rows))
        self.peaks['peak_output_bytes'] = max(self.peaks['peak_output_bytes'], output_bytes)
        self.peaks['peak_filesystem_used_bytes'] = max(self.peaks['peak_filesystem_used_bytes'], used)
        self.peaks['busy_core_seconds'] += busy * dt
        self.peaks['sampled_seconds'] += dt
        self.peaks['latest'] = row
        frozen.write_json(self.output / 'resources.json', self.peaks)
        with (self.output / 'resources.jsonl').open('a') as stream:
            stream.write(json.dumps(row) + '\n')
        with (self.output / 'weights.jsonl').open('a') as stream:
            stream.write(json.dumps(dict(unix=row['unix'], busy_cores=round(busy, 3),
                                         running_weight=round(self.args.running_weight, 3),
                                         active_jobs=self.args.running_jobs,
                                         accounting=snapshot)) + '\n')
        self.last = now
        self.previous = {key: value[0] for key, value in rows.items()}
        self.previous_cgroup = usage
        self.previous_throttled_usec = throttled_usec
        self.sample_count += 1

    def run(self):
        while not self.stop.wait(max(1, self.args.sample_sec)):
            try:
                self.sample()
            except Exception as error:
                with (self.output / 'monitor-errors.jsonl').open('a') as stream:
                    stream.write(json.dumps(dict(unix=time.time(), error=type(error).__name__,
                                                 message=str(error))) + '\n')
                time.sleep(1)

    def __enter__(self):
        self.previous_throttled_usec = 0
        self.sample()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join()
        self.sample()


def load_prior(args, epoch):
    path = frozen.repo_path(args.carry_results)
    prior_dir = path.parent
    prior_build = json.loads((prior_dir / 'build.json').read_text())
    prior_scope = json.loads((prior_dir / 'scope.json').read_text())
    rows = json.loads(path.read_text())
    if len({r['item_id'] for r in rows}) != len(rows):
        raise ValueError('carry results contain duplicate item ids')
    for name, digest in prior_build['artifacts'].items():
        if name in epoch['artifacts'] and epoch['artifacts'][name] != digest:
            raise ValueError('carry build artifact changed: ' + name)
    old_files = prior_build['source']['files']
    new_files = epoch['source']['files']
    added = set(new_files) - set(old_files)
    removed = set(old_files) - set(new_files)
    changed = {name for name in old_files if name in new_files and old_files[name] != new_files[name]}
    allowed = {'scripts/run_full609_core_budget.py'}
    if added - allowed or removed or (changed - allowed):
        raise ValueError('source changed while carrying PASS: added=%s removed=%s changed=%s' % (
            sorted(added - allowed), sorted(removed)[:8], sorted(changed - allowed)[:8]))
    if prior_scope['original_manifest_sha256'] != epoch['original_manifest_sha256']:
        raise ValueError('carry results used a different original manifest')
    return path, prior_build, prior_scope, rows


def validate_carried_pass(row, epoch):
    if row.get('status') != 'PASS':
        return False, 'not PASS'
    if not (row.get('verified') is True and row.get('exit_code') == 0
            and row.get('verify_executed') is True):
        return False, 'missing strict verifier/exit receipt'
    if row.get('retention_policy') != 'PASS_SUMMARY_VERDICT_ONLY':
        return False, 'not PASS-pruned retention'
    if (row.get('identity') or {}).get('binary_sha256') != \
            epoch['identity']['binary_sha256']:
        return False, 'build identity differs'
    log = Path(row['log_base'])
    verdict = log / 'verdict.json'
    if not verdict.is_file():
        return False, 'missing verdict.json'
    receipt = json.loads(verdict.read_text())
    if (receipt.get('status') != 'PASS' or receipt.get('item_id') != row['item_id']
            or receipt.get('run_id') != row.get('run_id') or receipt.get('verified') is not True):
        return False, 'verdict receipt mismatch'
    if row.get('tc') in (260, 264):
        streaming_impl = row.get('streaming_implementation') or {}
        stats = row.get('checker_stats') or {}
        close = row.get('evidence_close') or {}
        if (streaming_impl.get('binary_sha256') != EXPECTED['build/streaming_order_checker']
                or stats.get('verdict') != 'PASS' or stats.get('archives_verified') is not True
                or close.get('gzip_footers_verified') is not True
                or close.get('zstd_roundtrips_verified') is not True):
            return False, 'streaming/EOF closure receipt incomplete'
    return True, None


def carry_results(path, rows, epoch):
    prior_sha = frozen.sha256(path)
    carried, rejected = {}, {}
    for row in rows:
        item_id = row['item_id']
        status = row.get('status')
        if status == 'PASS':
            ok, reason = validate_carried_pass(row, epoch)
            if not ok:
                rejected[item_id] = reason
                continue
            resumed = dict(row, carried=True, resumed_from=str(path),
                           resumed_source_sha256=prior_sha)
            if not row.get('carried_from'):
                resumed['carried_from'] = str(path)
                resumed['carried_source_sha256'] = prior_sha
            resumed.setdefault('carried_original_status', 'PASS')
            carried[item_id] = resumed
        elif status == 'BLOCKED':
            resumed = dict(row, carried=True, resumed_from=str(path),
                           resumed_source_sha256=prior_sha)
            if not row.get('carried_from'):
                resumed['carried_from'] = str(path)
                resumed['carried_source_sha256'] = prior_sha
            resumed.setdefault('carried_original_status', 'BLOCKED')
            carried[item_id] = resumed
    return carried, rejected, prior_sha


def blocked_row(matrix, item, reason):
    return dict(matrix.blocked(item, [], reason), raw_status='BLOCKED')


def prepare(matrix, original, carried):
    """Prepare absent items: HA/TC254 BLOCKED, everything else runnable."""
    pending, blocked = [], {}
    for item in original:
        item = dict(item)
        item_id = item['item_id']
        if item_id in carried:
            continue
        if item['arm'] == 'ha-vi' or item['tc'] == 254:
            reason = (BLOCKED_REASONS['ha-vi'] if item['arm'] == 'ha-vi'
                      else BLOCKED_REASONS[None])
            blocked[item_id] = blocked_row(matrix, item, reason)
            continue
        for name in ('identity', 'run_identity', 'session_id', 'checker_timeout_sec',
                     'concurrency_slots', 'checker_jobs'):
            item.pop(name, None)
        item.update(matrix.freeze_deadline(item))
        assert item['watchdog_sample_sec'] == 5 and item['watchdog_stall_sec'] == 120, item_id
        pending.append(item)
    return pending, blocked


def budget_schedule(matrix, manifest, args, output, guard, carried=None, telemetry=None):
    """Weighted-core first-fit/LPT admission; job count is emergent."""
    results = dict(carried or getattr(args, 'carried', {}) or {})
    pending = [dict(item) for item in manifest if item['item_id'] not in results]
    clusters, regressions = matrix.dependency_index(manifest)
    active = {}
    used_weight = 0.0
    used_ram = 0.0
    last_sample = time.monotonic()
    stats = dict(admission='weighted-core-budget', cores=args.cores,
                 peak_jobs=0, peak_weight=0.0, peak_ram_gib=0.0,
                 weight_seconds=0.0, ram_gib_seconds=0.0, started=0,
                 emergent_jobs=0, max_threads=args.max_threads)
    schedule_start = time.monotonic()
    args.running_jobs = 0
    args.running_weight = 0.0

    def publish():
        args.running_jobs = len(active)
        args.running_weight = used_weight
        now = time.monotonic()
        remaining = sum(matrix.prediction(i) * args.accounting.weight(i) for i in pending)
        longest = max((matrix.prediction(i) for i in pending), default=0)
        payload = dict(stats, used_weight=round(used_weight, 3),
                       used_ram_gib=round(used_ram, 3),
                       active=[item['item_id'] for item, _ in active.values()],
                       active_jobs=len(active), pending=len(pending),
                       elapsed_sec=now - schedule_start,
                       estimated_remaining_sec=max(remaining / max(1.0, args.cores),
                                                   longest),
                       accounting=args.accounting.snapshot(),
                       weights=args.accounting.snapshot()['weights'])
        frozen.write_json(output / 'scheduler.json', payload)
        if telemetry:
            telemetry(payload)

    with concurrent.futures.ThreadPoolExecutor(max_workers=args.max_threads) as pool:
        while pending or active:
            now = time.monotonic()
            stats['weight_seconds'] += used_weight * (now - last_sample)
            stats['ram_gib_seconds'] += used_ram * (now - last_sample)
            last_sample = now
            ready = []
            for item in list(pending):
                state, deps = matrix.dependency_state(item, clusters, regressions, results)
                if state == 'BLOCKED':
                    row = matrix.blocked(item, deps)
                    results[item['item_id']] = row
                    pending.remove(item)
                    yield row
                elif state == 'READY':
                    ready.append(item)
            ready.sort(key=lambda i: (-i['predicted_sec'], i['shard'], i['item_id']))
            for item in ready:
                disk = getattr(args, 'disk_guard', None)
                if disk:
                    try:
                        disk.check()
                    except RuntimeError:
                        pass
                    if disk.paused.is_set():
                        row = matrix.blocked(item, [], 'ERROR_RESOURCE_DISK: admission paused')
                        results[item['item_id']] = row
                        pending.remove(item)
                        yield row
                        continue
                weight = args.accounting.weight(item)
                executor_ram = matrix.executor_rss_kib() / 2**20
                if used_weight + weight > args.cores + 1e-9:
                    continue
                if used_ram + item['ram_gib'] + executor_ram > args.ram_gib:
                    continue
                future = pool.submit(matrix.execute, item, args, output, guard)
                active[future] = (item, weight)
                pending.remove(item)
                used_weight += weight
                used_ram += item['ram_gib']
                stats['started'] += 1
                stats['peak_weight'] = max(stats['peak_weight'], used_weight)
                stats['peak_ram_gib'] = max(stats['peak_ram_gib'], used_ram)
                stats['peak_jobs'] = max(stats['peak_jobs'], len(active))
                stats['emergent_jobs'] = stats['peak_jobs']
            publish()
            if not active:
                if pending:
                    raise ValueError('no ready item fits core/RAM budget, or incomplete DAG')
                break
            done, _ = concurrent.futures.wait(active, timeout=5,
                                              return_when=concurrent.futures.FIRST_COMPLETED)
            now = time.monotonic()
            stats['weight_seconds'] += used_weight * (now - last_sample)
            stats['ram_gib_seconds'] += used_ram * (now - last_sample)
            last_sample = now
            for future in done:
                item, weight = active.pop(future)
                used_weight -= weight
                used_ram -= item['ram_gib']
                try:
                    row = future.result()
                except Exception as error:
                    row = dict(item, status='ERROR', verified=False, exit_code=125,
                               reason='%s: %s' % (type(error).__name__, error), elapsed_sec=0)
                results[item['item_id']] = row
                yield row
            publish()
    args.running_jobs = 0
    args.running_weight = 0.0
    if telemetry:
        elapsed = time.monotonic() - schedule_start
        telemetry(dict(stats, used_weight=0, used_ram_gib=0, active=[], active_jobs=0,
                       pending=0, elapsed_sec=elapsed, estimated_remaining_sec=0,
                       accounting=args.accounting.snapshot(), weights=args.accounting.snapshot()['weights'],
                       measured_core_utilization=(stats['weight_seconds'] /
                           max(.001, elapsed * args.cores))))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--original', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--carry-results', type=Path, required=True,
                   help='prior results.json containing authenticated PASS/BLOCKED rows')
    p.add_argument('--cores', type=int, default=450, help='weighted core budget (<= cgroup quota)')
    p.add_argument('--checker-jobs', type=int, default=32)
    p.add_argument('--checker-stall-sec', type=int, default=900,
                    help='checker tooling no-progress bound; protocol watchdog stays 5s/120s')
    p.add_argument('--checker-decode-stall-sec', type=int, default=900,
                   help='initial decode/authentication no-byte/no-I/O bound, not total checker time')
    p.add_argument('--ram-gib', type=int, default=700)
    p.add_argument('--disk-reserve-gib', type=int, default=40)
    p.add_argument('--sample-sec', type=int, default=5)
    p.add_argument('--ema-alpha', type=float, default=0.05)
    p.add_argument('--max-threads', type=int, default=256)
    p.add_argument('--dry-run', action='store_true')
    args = p.parse_args()
    if min(args.checker_stall_sec, args.checker_decode_stall_sec) <= 0:
        p.error('checker inactivity bounds must be positive')
    if not Path('/.dockerenv').exists():
        p.error('Docker ubcc-dev:ubuntu20.04 required')
    if args.cores < 1 or args.cores > 450:
        p.error('--cores must be in [1,450] for the 450-core container quota')

    original_path = args.original / 'manifest.json'
    original = json.loads(original_path.read_text())
    assert len(original) == len({i['item_id'] for i in original}) == 609
    output = frozen.repo_path(args.output)
    artifacts = {name: frozen.sha256(frozen.ROOT / name) for name in
                 list(EXPECTED) + ['build/bin/networksim', 'build/bin/barrier_manager'] +
                 sorted({i['workload'] for i in original if i['arm'] != 'ha-vi' and i['tc'] != 254})}
    assert all(artifacts[n] == digest for n, digest in EXPECTED.items()), artifacts
    source = frozen.source_snapshot()
    epoch = dict(status='PASS', artifacts=artifacts, source=source, identity=dict(
        source_sha256=source['sha256'], binary_sha256=frozen.digest_json(artifacts),
        model_sha256=frozen.model_snapshot()['sha256']))
    epoch['original_manifest_sha256'] = frozen.sha256(original_path)
    prior_path, prior_build, prior_scope, prior_rows = load_prior(args, epoch)

    output.mkdir(parents=True, exist_ok=False)
    args.scratch_root = output / 'scratch'
    args.scratch_root.mkdir()
    disk_directory(output)
    disk_directory(args.scratch_root)
    launcher = closed.make_launcher(output)
    import subprocess
    subprocess.run(['bash', '-n', str(launcher)], check=True)
    matrix = streaming.runtime_matrix(output, launcher)
    original_freeze = matrix.freeze_deadline

    def freeze_deadline(item, predicted=None):
        deadlines = original_freeze(item, predicted)
        # Tooling no-progress bound only. Protocol watchdog_* remains 5s/120s.
        deadlines['checker_tooling_stall_sec'] = args.checker_stall_sec
        deadlines['checker_decode_stall_sec'] = args.checker_decode_stall_sec
        return deadlines

    matrix.freeze_deadline = freeze_deadline

    def schedule(manifest, args, output_dir, guard, carried=None, telemetry=None):
        return budget_schedule(matrix, manifest, args, output_dir, guard, carried, telemetry)

    matrix.schedule = schedule
    carried, rejected, prior_sha = carry_results(prior_path, prior_rows, epoch)
    for item in original:
        row = carried.get(item['item_id'])
        if row and row['status'] == 'BLOCKED':
            expected_reason = (BLOCKED_REASONS['ha-vi'] if item['arm'] == 'ha-vi'
                               else BLOCKED_REASONS[None])
            assert row['reason'] == expected_reason, item['item_id']
    pending, blocked = prepare(matrix, original, carried)
    runnable = matrix.bind_identity(pending, epoch)
    result_map = dict(carried)
    result_map.update(blocked)
    manifest_map = dict(result_map)
    manifest_map.update({item['item_id']: item for item in runnable})
    manifest = [manifest_map[item['item_id']] for item in original]
    assert len(manifest) == 609, len(manifest)
    assert len(result_map) == len(carried) + len(blocked)
    assert len(runnable) == 609 - len(result_map), (len(runnable), len(result_map))
    assert len({i['item_id'] for i in runnable}) == len(runnable)
    assert sum(1 for r in manifest if r.get('status') == 'BLOCKED') == 250
    scheduled_total = len(runnable)

    args.archive_logs = True
    args.stop_on_fail = False
    args.ram_gib = min(args.ram_gib, matrix.legacy.available_ram_gib())
    args.disk_guard = matrix.DiskAdmission(output, args.disk_reserve_gib * 2**30)
    args.accounting = CoreAccounting(args.cores, alpha=args.ema_alpha)
    args.carried = carried
    args.blocked = blocked
    args.running_jobs = 0
    args.running_weight = 0.0
    args.slots = args.cores
    args.jobs = 0
    frozen.write_json(output / 'build.json', epoch)
    frozen.write_json(output / 'scope.json', dict(
        total=609, executed=359, blocked=250, scheduled_this_run=scheduled_total,
        carried_pass=sum(1 for r in carried.values() if r['status'] == 'PASS'),
        carried_blocked=sum(1 for r in carried.values() if r['status'] == 'BLOCKED'),
        prior_rows=len(prior_rows), prior_counts=counts(prior_rows),
        prior_results=str(prior_path), prior_results_sha256=prior_sha,
        resumed=True, resume_note='PASS/BLOCKED carried from prior results; non-pass rerun',
        prior_build_sha256=frozen.sha256(prior_path.parent / 'build.json'),
        prior_build_identity=prior_build['identity'], carry_rejections=rejected,
        original_manifest=str(original_path),
        original_manifest_sha256=epoch['original_manifest_sha256'],
        admission='weighted-core-budget', cores_budget=args.cores,
        checker_weight=CHECKER_WEIGHT,
        initial_weights=PRIOR_WEIGHTS, initial_overhead_margin=1.06,
        ema_alpha=args.ema_alpha,
        weight_recalibration='per-topology EMA over per-run measured sim cores; bounded overhead-margin EMA',
        attribution='E2E_RUN_ID environment + command-line run paths + parent chain',
        job_count='emergent; not fixed',
        checker_jobs=args.checker_jobs,
        checker_tooling_stall_sec=args.checker_stall_sec,
        checker_decode_stall_sec=args.checker_decode_stall_sec,
        watchdog_sample_sec=5, watchdog_stall_sec=120,
        checker='verify.py default TC260/264 streaming; native streaming checker; no full-history',
        memory_kill_enabled=False, scratch=str(args.scratch_root),
        scratch_filesystem='real disk (XFS /mnt/data-xfs)', tmpfs_scratch=False,
        retention='PASS -> summary+verdict only; non-PASS -> zstd lossless archive'))
    started = time.time()

    def persist(final=False):
        rows = [result_map[i['item_id']] for i in original if i['item_id'] in result_map]
        completed_this_run = sum(1 for r in rows if not r.get('carried'))
        green = (len(rows) == 609 and counts(rows)['PASS'] == 359)
        summary = dict(
            total=609, completed=len(rows), completed_this_run=completed_this_run,
            pending_remaining=609 - len(rows), scheduled_this_run=scheduled_total,
            counts=counts(rows), raw_counts=counts(rows, 'raw_status'),
            carried_pass=sum(1 for r in rows if r.get('carried') and r.get('status') == 'PASS'),
            carried_blocked=sum(1 for r in rows if r.get('carried') and r.get('status') == 'BLOCKED'),
            carried_rejected=rejected,
            failing_set=[{k: r.get(k) for k in ('item_id', 'status', 'reason', 'exact_reason', 'log_base')}
                         for r in rows if r['status'] not in ('PASS', 'BLOCKED')],
            blocked_classes=dict(Counter(r['reason'] for r in rows if r['status'] == 'BLOCKED')),
            by_tc={str(tc): counts([r for r in rows if r['tc'] == tc])
                   for tc in sorted({i['tc'] for i in original})},
            started=started, finished=time.time() if final else None,
            elapsed_sec=time.time() - started,
            ubcc_executed_subset_fully_green=green,
            ubcc_pass=counts(rows)['PASS'], ubcc_executed=359,
            prior_passes_reused=sum(1 for r in rows if r.get('carried') and r.get('status') == 'PASS'),
            admission='weighted-core-budget', cores_budget=args.cores,
            weights=args.accounting.snapshot()['weights'],
            accounting=args.accounting.snapshot(),
            final=final)
        frozen.write_json(output / 'results.json', rows)
        frozen.write_json(output / 'summary.json', summary)
        with (output / 'results.tsv').open('w') as stream:
            writer = csv.DictWriter(stream, fieldnames=('item_id', 'status', 'raw_status', 'reason',
                                   'exact_reason', 'log_base'), delimiter='\t', extrasaction='ignore')
            writer.writeheader()
            writer.writerows(rows)

    frozen.write_json(output / 'manifest.json', manifest)
    persist()
    if args.dry_run:
        print(json.dumps(dict(
            status='DRY_RUN', original=len(original),
            prior_rows=len(prior_rows), prior_counts=counts(prior_rows),
            carried_pass=sum(1 for r in carried.values() if r['status'] == 'PASS'),
            carried_blocked=sum(1 for r in carried.values() if r['status'] == 'BLOCKED'),
            carry_rejections=rejected,
            pending=scheduled_total,
            pending_by_topo=dict(Counter(i['topo'] for i in runnable)),
            pending_by_tc=dict(Counter(str(i['tc']) for i in runnable)),
            blocked=sum(1 for r in manifest if r.get('status') == 'BLOCKED'),
            manifest=len(manifest),
            weights=args.accounting.snapshot(),
            epoch=dict(identity=epoch['identity'],
                       artifacts={k: epoch['artifacts'][k] for k in EXPECTED}),
            source_files=len(source['files'])), indent=2, sort_keys=True))
        return 0
    with BudgetMonitor(output, args) as monitor:
        for row in matrix.schedule(runnable, args, output, frozen.FrozenArtifacts(epoch),
                                   telemetry=lambda stats: frozen.write_json(output / 'scheduler.json', stats)):
            result_map[row['item_id']] = row
            persist()
            print('[core450 %d/609] %s %s %s' % (
                len(result_map), row['status'], row['item_id'], row['reason']), flush=True)
    assert len(result_map) == 609, len(result_map)
    assert all(frozen.sha256(frozen.ROOT / n) == digest for n, digest in artifacts.items())
    assert frozen.source_snapshot()['sha256'] == source['sha256']
    assert frozen.sha256(original_path) == epoch['original_manifest_sha256']
    assert frozen.sha256(prior_path) == prior_sha
    frozen.write_json(output / 'final-hash-check.json', dict(
        status='PASS', artifacts_unchanged=True, source_unchanged=True,
        original_manifest_unchanged=True, prior_results_unchanged=True,
        artifacts={k: artifacts[k] for k in EXPECTED}, finished=time.time()))
    persist(final=True)
    rows = [result_map[i['item_id']] for i in original]
    return int(any(r['status'] not in ('PASS', 'BLOCKED') for r in rows))


if __name__ == '__main__':
    raise SystemExit(main())
