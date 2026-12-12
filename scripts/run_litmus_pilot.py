#!/usr/bin/env python3
"""Litmus matrix runner with weighted core-budget admission.

This wraps the frozen Phase-1 matrix executor without modifying Phase-1 tests
or the formal matrix DAG.  It can run a single representative variant (the
original pilot mode) or the complete litmus config set (all variants/domains,
all three arms, all three topologies), and admits runs by core weight instead
of a fixed job count:

    admit iff max(running_weight, measured_cgroup_busy_cores) + weight <= --cores

Weights are the per-run gem5+ubio+networksim+supervisor busy-core ceilings
(2n1s 9.9, 2n2s 15.1, 8n1s 33.8).  The container cgroup is capped at --cores
so unmodelled overhead cannot silently exceed the budget.

Every run uses the same strict verifier, real-disk checker scratch, protocol
watchdog (5 s sample / 120 s stall), PASS summary+verdict-only retention and
lossless zstd archival for non-PASS evidence as the formal matrix.
"""
import argparse
import concurrent.futures
import csv
import json
import os
from pathlib import Path
import re
import shutil
import statistics
import sys
import threading
import time
import uuid
from collections import Counter, defaultdict

sys.path.insert(0, str(Path(__file__).resolve().parent))
import archive_run_logs as archive
import bounded_logs as logs
import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as matrix
import run_se_atomic_matrix as legacy

ROOT = frozen.ROOT
# Measured peak busy cores (gem5+ubio+networksim+supervisor+verifier) from the
# 20261103/20261104 pilots: 2n1s 9.9, 2n2s 15.1, 8n1s 33.8.  These are
# conservative ceilings, rounded up to 0.1 core, so admission never plans above
# the core budget while real busy cores are monitored.
WEIGHTS = {'2n1s': 9.90, '2n2s': 15.10, '8n1s': 33.80}
WEIGHT_BASIS = {'2n1s': 'measured pilot ceiling 9.9 cores',
                '2n2s': 'measured pilot ceiling 15.1 cores',
                '8n1s': 'measured pilot ceiling 33.8 cores'}
TOPOS = ('2n1s', '2n2s', '8n1s')
ARMS = ('vanilla', 'optimized', 'ha-vi')
DEFAULT_VARIANT = 'dmb-osh'
DEFAULT_DOMAIN = 'split-ISH'
ALL_VARIANTS = 'all'
ALL_DOMAINS = 'all'


def selection(text, allowed=None):
    values = []
    for part in str(text).split(','):
        part = part.strip()
        if not part:
            continue
        match = re.fullmatch(r'(\d+)(?:\.\.|-)(\d+)', part)
        if match:
            values.extend(str(x) for x in range(int(match.group(1)), int(match.group(2)) + 1))
        else:
            values.append(part)
    if not values or len(set(values)) != len(values):
        raise ValueError('empty or duplicate selection: ' + str(text))
    if allowed is not None and set(values) - set(allowed):
        raise ValueError('selection outside allowed set: ' + str(sorted(set(values) - set(allowed))))
    return values


def tc_group(text):
    values = [int(x) for x in selection(text)]
    if not values:
        raise ValueError('empty TC group')
    return values


def artifact_identity(items):
    """Hash the exact binaries/workloads this pilot will execute.

    The formal Phase-1 epoch is intentionally not re-sealed here: the pilot
    does not run the complete 504-config build gate and must not claim it did.
    The receipt below is a pilot identity, not a replacement Phase-1 epoch.
    """
    names = ['build/ARM/gem5.opt', 'build/bin/ubio', 'build/bin/networksim',
             'build/bin/barrier_manager']
    receipt = ROOT / 'build/m1/model-receipt.json'
    if receipt.is_file():
        names.append('build/m1/model-receipt.json')
    names.extend(sorted({item['workload'] for item in items}))
    missing = [name for name in names if not (ROOT / name).is_file()]
    if missing:
        raise ValueError('missing pilot artifact(s): ' + ', '.join(missing))
    artifacts = {name: frozen.sha256(ROOT / name) for name in names}
    source = frozen.source_snapshot()
    model = frozen.model_snapshot()
    identity = dict(source_sha256=source['sha256'],
                    binary_sha256=frozen.digest_json(artifacts),
                    model_sha256=model['sha256'])
    return dict(status='PASS', artifacts=artifacts, identity=identity,
                source_files=source['files'], model_files=model['files'])


def pilot_deadline(item, predicted=None):
    """Hard wall deadline split into simulation, observation and drain.

    The matrix executor sums the three stage budgets.  Keeping their sum at
    --deadline makes the per-run deadline independent of progress ticks.
    """
    args = PILOT_ARGS
    observation = max(1, int(args.observation_sec))
    drain = max(1, int(args.drain_sec))
    simulation = max(1, int(args.deadline_sec) - observation - drain)
    units = matrix.work_units(item)
    total = simulation + observation + drain
    return dict(predicted_sec=float(predicted if predicted is not None else total),
                timeout_sec=total, simulation_timeout_sec=simulation,
                observation_timeout_sec=observation, observation_max_sec=observation,
                evidence_drain_timeout_sec=drain,
                checker_tooling_stall_sec=120, checker_decode_stall_sec=300,
                injection_budget_sec=0, watchdog_sample_sec=5,
                watchdog_stall_sec=120, stage_seconds=120,
                stage_ticks=10 ** 15,
                budget_contract=dict(units, profile=list(matrix.budget_profile(item)),
                    coefficients=matrix.budget_coefficients(item),
                    startup_sec=matrix.STARTUP[item['topo']],
                    predicted_sec=float(predicted if predicted is not None else total),
                    timeout_sec=total))


class CoreMonitor:
    """Sample cgroup busy cores and per-run process cores on real time."""

    def __init__(self, output, sample_sec=5.0):
        self.output = Path(output)
        self.sample_sec = float(sample_sec)
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.running_weight = 0.0
        self.active_jobs = 0
        self.last_time = time.monotonic()
        self.last_usage = None
        self.last_throttled_usec = 0
        self.last_ticks = {}
        self.per_run_peak = defaultdict(float)
        self.per_run_last = {}
        self.last_busy = 0.0
        self.cgroup_path, self.usage_key = self.cgroup_source()
        self.hz = os.sysconf('SC_CLK_TCK')
        self.peaks = dict(peak_busy_cores=0.0, peak_running_weight=0.0,
                          peak_active_jobs=0, peak_output_bytes=0,
                          peak_filesystem_used_bytes=0,
                          busy_core_seconds=0.0, sampled_seconds=0.0)
        self.samples = 0
        self.output_bytes = 0
        self.last_output_sample = 0.0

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

    def set_running(self, weight, jobs):
        with self.lock:
            self.running_weight = float(weight)
            self.active_jobs = int(jobs)

    def busy_cores(self):
        return float(self.last_busy)

    @staticmethod
    def tree_bytes(base):
        total = 0
        for parent, dirs, files in os.walk(base, onerror=lambda error: None):
            for name in files:
                path = Path(parent) / name
                try:
                    if not path.is_symlink():
                        total += path.lstat().st_size
                except OSError:
                    continue
        return total

    def _per_run_cores(self, now, dt):
        run_cores = defaultdict(float)
        rows = {}
        for root in Path('/proc').iterdir():
            if not root.name.isdigit():
                continue
            try:
                argv = (root / 'cmdline').read_bytes().split(b'\0')
                cmd = argv[0].decode(errors='replace') + ' ' + ' '.join(
                    a.decode(errors='replace') for a in argv[1:] if a)
                if not any(marker in cmd for marker in
                           ('gem5.opt', '/ubio', ' /ubio ', 'networksim',
                            'run_supervisor.py', 'verify.py', 'protocol_watchdog.py')):
                    continue
                stat = (root / 'stat').read_text().rsplit(')', 1)[1].split()
                ticks = int(stat[11]) + int(stat[12])
                birth = int(stat[19])
                environ = (root / 'environ').read_bytes().split(b'\0')
            except (OSError, ValueError, IndexError):
                continue
            run_id = None
            for entry in environ:
                if entry.startswith(b'E2E_RUN_ID='):
                    run_id = entry.split(b'=', 1)[1].decode(errors='replace')
                    break
            if not run_id:
                continue
            key = (int(root.name), birth)
            rows[key] = ticks
            previous = self.last_ticks.get(key)
            if previous is not None:
                run_cores[run_id] += max(0, ticks - previous) / self.hz / dt
        self.last_ticks = rows
        for run_id, cores in run_cores.items():
            self.per_run_peak[run_id] = max(self.per_run_peak[run_id], cores)
            self.per_run_last[run_id] = cores
        return {key: round(value, 3) for key, value in run_cores.items()}

    def sample(self):
        now = time.monotonic()
        dt = max(1e-3, now - self.last_time)
        usage, nr_throttled, throttled_usec = self.cgroup_state()
        if self.last_usage is None:
            busy = 0.0
            throttled_delta = 0
        else:
            busy = max(0.0, usage - self.last_usage) / dt
            throttled_delta = max(0, throttled_usec - self.last_throttled_usec)
        per_run = self._per_run_cores(now, dt)
        self.last_busy = busy
        with self.lock:
            weight = self.running_weight
            jobs = self.active_jobs
        state = os.statvfs(self.output)
        used = (state.f_blocks - state.f_bfree) * state.f_frsize
        if now - self.last_output_sample >= 60:
            total = 0
            for base in (self.output / 'runs', self.output / 'scratch', ROOT / 'build/runs'):
                if base.is_dir():
                    total += self.tree_bytes(base)
            self.output_bytes = total
            self.last_output_sample = now
        row = dict(unix=time.time(), monotonic=now, interval_sec=dt,
                   busy_cores=round(busy, 3), running_weight=round(weight, 3),
                   active_jobs=jobs, per_run_cores=per_run,
                   output_bytes=self.output_bytes,
                   filesystem_used_bytes=used,
                   filesystem_available_bytes=state.f_bavail * state.f_frsize,
                   nr_throttled=nr_throttled,
                   throttled_frac=round(throttled_delta / (dt * 1e6), 6),
                   load=list(os.getloadavg()))
        self.peaks['peak_busy_cores'] = max(self.peaks['peak_busy_cores'], busy)
        self.peaks['peak_running_weight'] = max(self.peaks['peak_running_weight'], weight)
        self.peaks['peak_active_jobs'] = max(self.peaks['peak_active_jobs'], jobs)
        self.peaks['peak_output_bytes'] = max(self.peaks['peak_output_bytes'], self.output_bytes)
        self.peaks['peak_filesystem_used_bytes'] = max(
            self.peaks['peak_filesystem_used_bytes'], used)
        self.peaks['peak_filesystem_available_bytes_min'] = min(
            self.peaks.get('peak_filesystem_available_bytes_min',
                           state.f_bavail * state.f_frsize),
            state.f_bavail * state.f_frsize)
        self.peaks['busy_core_seconds'] += busy * dt
        self.peaks['sampled_seconds'] += dt
        self.peaks['latest'] = row
        frozen.write_json(self.output / 'resources.json', self.peaks)
        with (self.output / 'resources.jsonl').open('a') as stream:
            stream.write(json.dumps(row) + '\n')
        self.last_time = now
        self.last_usage = usage
        self.last_throttled_usec = throttled_usec
        self.samples += 1

    def run(self):
        while not self.stop_event.wait(self.sample_sec):
            try:
                self.sample()
            except Exception as error:
                with (self.output / 'monitor-errors.jsonl').open('a') as stream:
                    stream.write(json.dumps(dict(unix=time.time(),
                                                 error=type(error).__name__,
                                                 message=str(error))) + '\n')

    def __enter__(self):
        self.sample()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop_event.set()
        self.thread.join()
        self.sample()
        self.peaks['per_run_peak_cores'] = {
            key: round(value, 3) for key, value in sorted(self.per_run_peak.items())}


def execute_one(item, args, output, guard):
    started = time.monotonic()
    try:
        record = matrix.execute(item, args, output, guard)
    except Exception as error:
        log = output / 'runs' / ('failed-' + uuid.uuid4().hex[:10])
        log.mkdir(parents=True, exist_ok=True)
        record = dict(item, status='ERROR', verified=False, exit_code=125,
                      reason='%s: %s' % (type(error).__name__, error),
                      log_base=str(log), guest_output=str(ROOT / 'build/runs' / log.name))
        frozen.write_json(log / 'result.json', record)
    record['pilot_elapsed_sec'] = round(time.monotonic() - started, 3)
    record['checker_time_sec'] = (record.get('checker_stats') or {}).get('elapsed_sec')
    record['simulation_sec'] = (record.get('stage_durations') or {}).get('simulation')
    record['startup_sec'] = (record.get('stage_durations') or {}).get('startup')
    # Historical field name retained for existing readers; its meaning is
    # "all requested rounds were observed", independent of the round count.
    record['completed_rounds'] = bool(
        record.get('status') == 'PASS' and record.get('verified') is True
        and record.get('litmus_observed_iterations') == item['rounds'])
    record['completed_100k'] = record['completed_rounds']
    record['observed_iterations'] = record.get('litmus_observed_iterations')
    record['item_rounds'] = item['rounds']
    log = Path(record['log_base'])
    guest = Path(record['guest_output'])
    record['output_bytes_before_archive'] = archive.byte_size((log, guest))
    record['evidence_bytes'] = sum(
        path.stat().st_size for path in log.rglob('*.oev.gz') if path.is_file())
    frozen.write_json(log / 'result.json', record)
    return record


def retain(record, output, scratch_root=None):
    started = time.monotonic()
    try:
        archive.archive_run(record)
        record['retention_sec'] = round(time.monotonic() - started, 3)
    except Exception as error:
        record['archive_error'] = '%s: %s' % (type(error).__name__, error)
        record['retention_sec'] = round(time.monotonic() - started, 3)
    if scratch_root is not None and record.get('run_id'):
        shutil.rmtree(Path(scratch_root) / record['run_id'], ignore_errors=True)
    ipc = record.get('ipc_dir')
    if ipc:
        shutil.rmtree(Path(ipc), ignore_errors=True)
    log = Path(record['log_base'])
    frozen.write_json(log / 'result.json', record)
    frozen.write_json(log / 'verdict.json', record)
    return record


def schedule(items, args, output, guard, monitor):
    pending = sorted(items, key=lambda item: (-WEIGHTS[item['topo']], item['item_id']))
    active = {}
    results = []
    running_weight = 0.0
    retention = None
    retention_jobs = []
    if getattr(args, 'retain_workers', 0):
        retention = concurrent.futures.ThreadPoolExecutor(
            max_workers=max(1, int(args.retain_workers)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=len(items)) as pool:
        while pending or active:
            for item in list(pending):
                weight = WEIGHTS[item['topo']]
                # Admission uses both the planned weights and the measured
                # cgroup busy cores, so a transient overshoot cannot silently
                # push the campaign above its core budget.  The job count is
                # emergent from packed weights.
                measured = monitor.busy_cores()
                if max(running_weight, measured) + weight <= args.cores + 1e-9:
                    future = pool.submit(execute_one, item, args, output, guard)
                    active[future] = item
                    pending.remove(item)
                    running_weight += weight
                    monitor.set_running(running_weight, len(active))
                    with (output / 'admission.jsonl').open('a') as stream:
                        stream.write(json.dumps(dict(
                            unix=time.time(), item_id=item['item_id'], topo=item['topo'],
                            arm=item['arm'], variant=item['variant'], domain=item['domain'],
                            weight=weight, running_weight=round(running_weight, 3),
                            measured_busy_cores=round(measured, 3),
                            active_jobs=len(active))) + '\n')
            if not active:
                if pending:
                    raise RuntimeError('no pending item fits the %s-core budget' % args.cores)
                break
            done, _ = concurrent.futures.wait(
                active, timeout=5, return_when=concurrent.futures.FIRST_COMPLETED)
            for future in done:
                item = active.pop(future)
                running_weight -= WEIGHTS[item['topo']]
                try:
                    record = future.result()
                except Exception as error:
                    record = dict(item, status='ERROR', verified=False, exit_code=125,
                                  reason='%s: %s' % (type(error).__name__, error),
                                  elapsed_sec=0, log_base='', guest_output='')
                results.append(record)
                monitor.set_running(running_weight, len(active))
                frozen.write_json(output / 'partial-results.json', results)
                if retention is not None:
                    retention_jobs.append(retention.submit(
                        retain, record, output, args.scratch_root))
    if retention is not None:
        for job in retention_jobs:
            try:
                job.result()
            except Exception:
                pass
        retention.shutdown(wait=True)
    return results


def projection(records, args, monitor=None, wall_sec=None):
    """Project 10k x 1/5 seeds at 300/400 cores from this measured matrix."""
    per_topo_rate = defaultdict(list)
    per_topo_elapsed = defaultdict(list)
    per_topo_sim = defaultdict(list)
    per_topo_bytes = defaultdict(list)
    for record in records:
        observed = record.get('observed_iterations') or 0
        simulation = record.get('simulation_sec') or 0
        elapsed = record.get('elapsed_sec') or 0
        if observed > 0 and simulation > 0:
            per_topo_rate[record['topo']].append(simulation / observed)
            per_topo_sim[record['topo']].append(simulation)
        if observed > 0 and elapsed > 0:
            per_topo_elapsed[record['topo']].append(elapsed)
        before = record.get('output_bytes_before_archive') or 0
        if observed > 0 and before > 0:
            per_topo_bytes[record['topo']].append(before / observed)
    rates = {topo: statistics.median(values) for topo, values in per_topo_rate.items()}
    elapsed = {topo: statistics.median(values) for topo, values in per_topo_elapsed.items()}
    if not elapsed:
        return dict(status='NO_DATA')
    # Formal matrix: 40 configs x 3 arms = 120 runs per topology per seed.
    runs_per_topo_per_seed = 120
    per_run = {}
    for topo in TOPOS:
        if topo in elapsed:
            per_run[topo] = elapsed[topo]
    if set(per_run) != set(TOPOS):
        return dict(status='NO_DATA', measured_topologies=sorted(per_run))
    avg_busy = ((monitor.peaks.get('busy_core_seconds', 0.0) /
                 max(1e-9, monitor.peaks.get('sampled_seconds', 0.0)))
                if monitor is not None else None)
    projection_result = dict(
        status='PROJECTED', rounds=args.rounds, seed=args.seed,
        formal_runs_per_seed=runs_per_topo_per_seed * len(TOPOS),
        formal_runs_5_seeds=runs_per_topo_per_seed * len(TOPOS) * 5,
        measured_sec_per_iteration={k: round(v, 6) for k, v in rates.items()},
        measured_elapsed_sec_per_run={k: round(v, 1) for k, v in per_run.items()},
        measured_output_bytes_per_iteration={k: int(v) for k, v in
                                             ((t, statistics.median(vs)) for t, vs in per_topo_bytes.items())},
        measured_wall_sec=round(wall_sec, 3) if wall_sec else None,
        measured_avg_busy_cores=round(avg_busy, 3) if avg_busy else None,
        assumptions=[
            '10k simulation scales linearly with observed litmus iterations',
            'per-topology elapsed is the median of this measured matrix and includes startup+checker+retention',
            'formal mix is 40 configs x 3 arms = 120 runs per topology per seed',
            'weight-second projection uses the measured core weights and per-topology elapsed',
            'ideal wall assumes perfect packing and no tail; same-utilization wall reuses the measured schedule',
            'checker/archive contention and I/O are excluded from the ideal projection',
        ])
    for seeds in (1, 5):
        for cores in (300, 400):
            weight_seconds = sum(runs_per_topo_per_seed * seeds * WEIGHTS[topo] *
                                 per_run[topo] for topo in TOPOS)
            projection_result['projected_wall_hours_10k_%dseed_at_%d_ideal' % (seeds, cores)] = round(
                weight_seconds / cores / 3600.0, 2)
    if wall_sec and avg_busy:
        projection_result['projected_wall_hours_10k_5seed_at_300_same_measured_utilization'] = round(
            wall_sec * 5 / 3600.0, 2)
        projection_result['projected_wall_hours_10k_5seed_at_300_ideal_from_measured_busy'] = round(
            wall_sec * 5 * avg_busy / 300.0 / 3600.0, 2)
        projection_result['projected_wall_hours_10k_5seed_at_400_ideal_from_measured_busy'] = round(
            wall_sec * 5 * avg_busy / 400.0 / 3600.0, 2)
    disk_per_run = {}
    for topo in TOPOS:
        values = [r.get('output_bytes_before_archive') or 0 for r in records
                  if r['topo'] == topo and (r.get('observed_iterations') or 0) > 0]
        if values:
            disk_per_run[topo] = statistics.median(values)
    projection_result['projected_disk_bytes_per_run_10k'] = {
        k: int(v) for k, v in disk_per_run.items()}
    projection_result['projected_peak_disk_bytes_single_topo'] = {
        topo: int(int(300 // WEIGHTS[topo]) * disk_per_run[topo])
        for topo in disk_per_run}
    return projection_result

def _busy_samples(output):
    values = []
    path = output / 'resources.jsonl'
    if path.is_file():
        for line in logs.lines(path):
            try:
                values.append(float(json.loads(line)['busy_cores']))
            except (ValueError, KeyError, TypeError):
                pass
    return values


def _p95(values):
    if not values:
        return 0.0
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(0.95 * (len(ordered) - 1)))]


def _group_stats(records, field):
    groups = defaultdict(list)
    for record in records:
        groups[record.get(field)].append(record)
    result = {}
    for key, rows in sorted(groups.items(), key=lambda item: str(item[0])):
        observed = [r.get('observed_iterations') or 0 for r in rows]
        elapsed = [r.get('elapsed_sec') or 0 for r in rows]
        result[str(key)] = dict(
            runs=len(rows), counts=dict(Counter(r.get('status') for r in rows)),
            iterations=sum(observed),
            median_elapsed_sec=round(statistics.median(elapsed), 1) if elapsed else 0,
            median_iterations=round(statistics.median(observed), 1) if observed else 0)
    return result


def write_outputs(output, items, records, args, monitor, wall_sec, free_before, free_after,
                  started_unix=None):
    counts = Counter(record.get('status') for record in records)
    for record in records:
        record['peak_cores'] = round(
            monitor.per_run_peak.get(record.get('run_id', ''), 0.0), 3)
    columns = ('item_id', 'tc', 'topo', 'arm', 'variant', 'domain', 'status', 'elapsed_sec',
               'simulation_sec', 'checker_time_sec', 'retention_sec', 'observed_iterations',
               'item_rounds', 'completed_rounds', 'output_bytes_before_archive',
               'output_bytes_after_archive', 'evidence_bytes', 'retention_policy',
               'peak_cores', 'peak_rss_kib', 'reason', 'log_base')
    temp = output / 'results.csv.tmp'
    with temp.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(records)
    temp.replace(output / 'results.csv')
    busy = _busy_samples(output)
    avg_busy = (monitor.peaks.get('busy_core_seconds', 0.0) /
                max(1e-9, monitor.peaks.get('sampled_seconds', 0.0)))
    p95_busy = _p95(busy)
    peak_busy = monitor.peaks.get('peak_busy_cores', 0.0)
    failing = [dict(item_id=r.get('item_id'), tc=r.get('tc'), topo=r.get('topo'),
                    arm=r.get('arm'), variant=r.get('variant'), domain=r.get('domain'),
                    status=r.get('status'), reason=r.get('reason'),
                    log_base=r.get('log_base'))
               for r in records if r.get('status') != 'PASS']
    summary = dict(
        campaign='litmus-formal-matrix', tc_group=args.tc_group,
        variants=(ALL_VARIANTS if args.variants == ALL_VARIANTS else list(args.variants)),
        domain=args.domain, seed=args.seed, seeds=[args.seed],
        rounds=args.rounds, topologies=list(args.topos), arms=list(args.arms),
        cores=args.cores, weights=WEIGHTS, weight_basis=WEIGHT_BASIS,
        admission_rule='max(sum(running_weight), measured_cgroup_busy_cores) + weight <= cores',
        deadline_sec=args.deadline_sec,
        runs=len(items), completed=len(records), counts=dict(counts),
        completed_rounds=sum(1 for r in records if r.get('completed_rounds')),
        iterations_total=sum(int(r.get('observed_iterations') or 0) for r in records),
        requested_iterations=len(items) * args.rounds,
        wall_sec=round(wall_sec, 3), wall_hours=round(wall_sec / 3600.0, 3),
        started_unix=started_unix, finished_unix=time.time(),
        avg_busy_cores=round(avg_busy, 3),
        p95_busy_cores=round(p95_busy, 3),
        peak_busy_cores=round(peak_busy, 3),
        avg_utilization=round(avg_busy / args.cores, 4),
        p95_utilization=round(p95_busy / args.cores, 4),
        peak_utilization=round(peak_busy / args.cores, 4),
        sampled_seconds=round(monitor.peaks.get('sampled_seconds', 0.0), 1),
        busy_core_seconds=round(monitor.peaks.get('busy_core_seconds', 0.0), 1),
        peak_running_weight=monitor.peaks.get('peak_running_weight'),
        peak_active_jobs=monitor.peaks.get('peak_active_jobs'),
        peak_output_bytes=monitor.peaks.get('peak_output_bytes'),
        peak_filesystem_used_bytes=monitor.peaks.get('peak_filesystem_used_bytes'),
        min_filesystem_available_bytes=monitor.peaks.get('peak_filesystem_available_bytes_min'),
        free_before=free_before, free_after=free_after,
        disk_used_delta=free_before - free_after,
        retention=dict(Counter(r.get('retention_policy') for r in records)),
        retention_sec_total=round(sum(r.get('retention_sec') or 0 for r in records), 3),
        by_topo=_group_stats(records, 'topo'),
        by_arm=_group_stats(records, 'arm'),
        by_tc=_group_stats(records, 'tc'),
        failing_set=failing,
        per_run_peak_cores=monitor.peaks.get('per_run_peak_cores', {}),
        projection=projection(records, args, monitor, wall_sec))
    frozen.write_json(output / 'summary.json', summary)
    frozen.write_json(output / 'results.json', records)
    frozen.write_json(output / 'campaign-items.json', items)
    print(json.dumps({k: summary[k] for k in (
        'runs', 'completed', 'counts', 'iterations_total', 'wall_sec',
        'avg_busy_cores', 'p95_busy_cores', 'peak_busy_cores',
        'peak_running_weight', 'peak_active_jobs', 'peak_output_bytes',
        'disk_used_delta')}, indent=2), flush=True)
    return summary


def parser():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--tc-group', default='256-259')
    p.add_argument('--variant', default=None,
                   help='single variant (legacy pilot mode); overrides --variants')
    p.add_argument('--variants', default=ALL_VARIANTS,
                   help="comma/range list or 'all' (default)")
    p.add_argument('--domain', default=ALL_DOMAINS,
                   help="split-ISH, wide-ISH or 'all' (default)")
    p.add_argument('--rounds', type=int, default=100000)
    p.add_argument('--seed', type=int, default=101)
    p.add_argument('--topos', default=','.join(TOPOS))
    p.add_argument('--arms', default=','.join(ARMS))
    p.add_argument('--cores', type=int, default=300)
    p.add_argument('--deadline-sec', type=int, default=7200)
    p.add_argument('--observation-sec', type=int, default=300)
    p.add_argument('--drain-sec', type=int, default=300)
    p.add_argument('--checker-jobs', type=int, default=1)
    p.add_argument('--retain-workers', type=int, default=0,
                   help='stream lossless retention in N background workers (0=after schedule)')
    p.add_argument('--item-prefix', default='litmus')
    p.add_argument('--scratch-root', type=Path)
    p.add_argument('--disk-reserve-gb', type=int, default=20)
    p.add_argument('--sample-sec', type=float, default=5.0)
    p.add_argument('--dry-run', action='store_true')
    return p


def main():
    p = parser()
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('Docker ubcc-dev:ubuntu20.04 required; no host fallback')
    global PILOT_ARGS
    PILOT_ARGS = args
    tcs = tc_group(args.tc_group)
    args.topos = selection(args.topos, TOPOS)
    args.arms = selection(args.arms, ARMS)
    if args.variant:
        variants = [args.variant]
        args.variants = variants
    elif str(args.variants).strip().lower() == ALL_VARIANTS:
        variants = None
        args.variants = ALL_VARIANTS
    else:
        variants = selection(args.variants)
        args.variants = variants
    if args.domain not in (ALL_DOMAINS, 'split-ISH', 'wide-ISH'):
        p.error('domain must be split-ISH, wide-ISH or all')
    if args.rounds < 1 or args.cores < 1 or args.deadline_sec <= args.observation_sec + args.drain_sec:
        p.error('rounds/cores must be positive and deadline must exceed observation+drain')
    selected_weight = sum(WEIGHTS[topo] for topo in args.topos)
    if selected_weight > args.cores:
        p.error('selected topology weights %.2f exceed %d-core budget' %
                (selected_weight, args.cores))
    output = frozen.repo_path(args.output)
    if output.exists() and any(output.iterdir()):
        p.error('output directory must be new/empty')
    output.mkdir(parents=True, exist_ok=True)
    args.scratch_root = frozen.repo_path(args.scratch_root or output / 'scratch')
    args.scratch_root.mkdir(parents=True, exist_ok=True)

    configs = matrix.configurations()
    available = [config for config in configs if config['tc'] in tcs]
    if variants is not None:
        missing = set(variants) - {config['variant'] for config in available}
        if missing:
            p.error('variants not defined for selected TCs: ' + ','.join(sorted(missing)))
    if args.domain != ALL_DOMAINS:
        missing = {args.domain} - {config['domain'] for config in available}
        if missing:
            p.error('domain not defined for selected TCs: ' + args.domain)
    selected_configs = [
        config for config in available
        if (variants is None or config['variant'] in variants)
        and (args.domain == ALL_DOMAINS or config['domain'] == args.domain)]
    items = []
    for config in selected_configs:
        if config['topo'] not in args.topos or config['arm'] not in args.arms:
            continue
        item = dict(config, stage='formal', seed=args.seed, rounds=args.rounds,
                    group='litmus-formal', entry='ordinary', single_lifecycle=True)
        item['item_id'] = '%s-%s-s%d' % (args.item_prefix, item['config_id'], args.seed)
        item['workload'] = 'build/m1/workloads/tc%d_%s.elf' % (item['tc'], item['topo'])
        item.update(legacy.resources(item))
        item.update(pilot_deadline(item))
        items.append(item)
    expected = sum(1 for config in selected_configs
                   if config['topo'] in args.topos and config['arm'] in args.arms)
    if not items or len(items) != expected:
        p.error('selected %d items, expected %d; check TC/variant/domain names' %
                (len(items), expected))
    epoch = artifact_identity(items)
    items = matrix.bind_identity(items, epoch)
    for item in items:
        item.update(pilot_deadline(item))
    guard = frozen.FrozenArtifacts(epoch)
    args.disk_guard = matrix.DiskAdmission(output, reserve=args.disk_reserve_gb * 2 ** 30)
    args.stop_event = threading.Event()
    args.archive_logs = False
    args.stop_on_fail = False
    frozen.write_json(output / 'campaign-identity.json', {
        'identity': epoch['identity'], 'artifacts': epoch['artifacts'],
        'source_files': epoch['source_files'], 'model_files': epoch['model_files'],
        'note': 'campaign identity, not a replacement Phase-1 build epoch'})
    frozen.write_json(output / 'campaign-items.json', items)
    state = os.statvfs(output)
    free_before = state.f_bavail * state.f_frsize
    print('campaign items=%d tcs=%s variants=%s domain=%s topos=%s arms=%s '
          'rounds=%d seed=%d deadline=%ds cores=%d retain_workers=%d' % (
              len(items), tcs, args.variants, args.domain, args.topos, args.arms,
              args.rounds, args.seed, args.deadline_sec, args.cores,
              args.retain_workers), flush=True)
    if args.dry_run:
        frozen.write_json(output / 'summary.json', dict(dry_run=True, items=items))
        return 0

    # The matrix executor calls module-level freeze_deadline at launch time.
    matrix.freeze_deadline = pilot_deadline
    started = time.monotonic()
    started_unix = time.time()
    with CoreMonitor(output, args.sample_sec) as monitor:
        monitor.set_running(0.0, 0)
        records = schedule(items, args, output, guard, monitor)
        monitor.sample()
        # In stream mode most rows are already retained.  Retry any missing
        # policy here, after all simulations have stopped, so a transient
        # archive failure cannot drop non-PASS evidence.
        for index, record in enumerate(records, 1):
            if not record.get('retention_policy'):
                retain(record, output, args.scratch_root)
                frozen.write_json(output / 'results.json', records)
                print('[retain %d/%d] %s %s' % (index, len(records),
                                                 record.get('status'), record['item_id']),
                      flush=True)
        wall_sec = time.monotonic() - started
        monitor.sample()
    state = os.statvfs(output)
    free_after = state.f_bavail * state.f_frsize
    summary = write_outputs(output, items, records, args, monitor, wall_sec,
                            free_before, free_after, started_unix=started_unix)
    return 0 if summary['counts'].get('PASS', 0) == len(items) else 1


if __name__ == '__main__':
    sys.exit(main())
