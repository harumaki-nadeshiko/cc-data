#!/usr/bin/env python3
"""Local Docker HA branch of the historical 609 contract; fail-closed sample gate."""
import argparse
from collections import Counter
import json
import math
import os
from pathlib import Path
import threading
import time

import phase1_artifacts as frozen
import run_phase1_wrapup_matrix as base
import run_upgrade_orphan_retest as original
import run_full609_streaming as streaming
import run_tc264_truncated_rerun as closed
from smoke_resources import ResourceMonitor


def items(enable_lifecycle=False):
    runnable, unavailable = original.items()
    selected, blocked = [], []
    for old in runnable + unavailable:
        if old['arm'] != 'ha-vi' and old['group'] != 'negative':
            continue
        item = dict(old)
        if item['tc'] == 254 and not enable_lifecycle:
            blocked.append(base.blocked(item, [],
                'TC254 requires explicit lifecycle qualification; drain scope is local CPU/Ruby, not distributed quiescence'))
            continue
        for key in ('status', 'reason', 'blocked_by', 'verified', 'elapsed_sec'):
            item.pop(key, None)
        if item['group'] == 'negative':
            item.update(arm='ha-vi', item_id=item['item_id'] + '-ha-vi',
                        source_item_id=old['item_id'])
        if item['tc'] == 254:
            item.update(domain=item.get('domain', 'split-ISH'), cluster='tc254',
                        entry='ordinary', threads=2, roles=1,
                        llsc_mode=item.get('monitor', 'legacy'),
                        contract='monitor-lifecycle', cpu_model='o3',
                        setup_cpu='o3', measurement_cpu='o3', final_cpu='o3',
                        setup_cpu_model='o3', measurement_cpu_model='o3',
                        final_cpu_model='o3', switches_expected=0,
                        single_lifecycle=True, lifecycle_drain_scope='local-cpu-ruby')
            item['config_id'] = ('tc254-%s-%s-%s-%s-%s' %
                                 (item['variant'], item['domain'],
                                  item.get('monitor', 'legacy'), item['topo'], item['arm']))
            item.update(base.cpu_mapping(item['topo'], 1, 2))
        item.update(index=len(selected), shard=len(selected) % 8,
                    workload=f'build/m1/workloads/tc{item["tc"]}_{item["topo"]}.elf')
        item.update(base.legacy.resources(item))
        item.update(base.freeze_deadline(item))
        selected.append(item)
    expected = (205, 0) if enable_lifecycle else (181, 24)
    assert (len(selected), len(blocked)) == expected, (len(selected), len(blocked))
    return selected, blocked


def sample_items(selected):
    # Cover every TC/variant/domain/monitor/entry, rotating all three topologies.
    # These are exact full-plan items: no reduction of rounds or four-stage fences.
    groups = {}
    for item in selected:
        key = tuple(item.get(k) for k in ('tc', 'variant', 'domain', 'entry', 'llsc_mode', 'monitor'))
        groups.setdefault(key, []).append(item)
    result = []
    for index, group in enumerate(groups.values()):
        topo = base.TOPOS[index % len(base.TOPOS)]
        result.append(next((i for i in group if i['topo'] == topo), group[0]))
    return result


class CoreMonitor(ResourceMonitor):
    """Exact process birth/PID accounting including descendants, 5-second samples."""
    def __init__(self, output, args):
        super().__init__(output, args)
        self.run_previous = {}
        self.weights = {t: 0.0 for t in base.TOPOS}
        self.samples = Counter()

    def sample(self):
        now = time.monotonic()
        dt = max(.001, now - self.last)
        records = {}
        for path in (self.output / 'runs').glob('*/matrix_item.json'):
            try:
                records[path.parent.name] = json.loads(path.read_text())['topo']
            except (OSError, ValueError):
                pass
        processes, owners = {}, {}
        for path in Path('/proc').iterdir():
            if not path.name.isdigit():
                continue
            try:
                cmd = (path / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
                fields = (path / 'stat').read_text().rsplit(')', 1)[1].split()
                processes[path.name] = (fields[1], fields[19], int(fields[11]) + int(fields[12]))
                run = next((r for r in records if r in cmd), None)
                if run:
                    owners[path.name] = run
            except (OSError, ValueError, IndexError):
                pass
        for _ in range(32):
            added = {pid: owners[row[0]] for pid, row in processes.items()
                     if pid not in owners and row[0] in owners}
            if not added:
                break
            owners.update(added)
        current, busy = {}, Counter()
        for pid, run in owners.items():
            _, birth, ticks = processes[pid]
            key = (pid, birth)
            current[key] = ticks
            if key in self.run_previous:
                busy[run] += max(0, ticks - self.run_previous[key]) / os.sysconf('SC_CLK_TCK') / dt
        self.run_previous = current
        for run, cores in busy.items():
            topo = records[run]
            self.weights[topo] = max(self.weights[topo], cores)
            self.samples[topo] += 1
        frozen.write_json(self.output / 'core-weights.json', dict(
            peak_cores=self.weights, samples=dict(self.samples), interval_sec=dt,
            admission_weights={t: max(1, math.ceil(v * 1.15)) for t, v in self.weights.items()}))
        super().sample()


def run(output, selected, blocked, args, epoch, stop):
    output.mkdir(parents=True, exist_ok=False)
    args.scratch_root = output / 'scratch'
    args.scratch_root.mkdir()
    from closed_evidence import disk_directory
    disk_directory(args.scratch_root)
    launcher = closed.make_launcher(output)
    streaming.EXPECTED['build/streaming_order_checker'] = epoch['artifacts']['build/streaming_order_checker']
    matrix = streaming.runtime_matrix(output, launcher)
    manifest = matrix.bind_identity(selected, epoch)
    frozen.write_json(output / 'manifest.json', manifest + blocked)
    frozen.write_json(output / 'build.json', epoch)
    args.stop_on_fail = stop
    args.stop_event = threading.Event()
    args.archive_logs = True
    args.disk_guard = matrix.DiskAdmission(output, args.disk_reserve_gib * 2**30)
    results = list(blocked)
    started = time.time()

    def persist(final=False):
        counts = Counter(r['status'] for r in results)
        frozen.write_json(output / 'results.json', results)
        frozen.write_json(output / 'summary.json', dict(
            total=len(manifest) + len(blocked), completed=len(results),
            counts={s: counts[s] for s in base.FINAL_STATES + ('STOPPED', 'NOT_RUN')},
            elapsed_sec=time.time()-started, final=final,
            executed_subset_green=counts['PASS'] == len(manifest),
            ha_full_green=(output.name == 'full' and len(manifest) == 205 and
                           not blocked and counts['PASS'] == 205 and
                           all(i['rounds'] == (3 if i['group'] == 'negative' else 1000)
                               for i in manifest)),
            failing_set=[{k: r.get(k) for k in ('item_id', 'status', 'reason', 'exact_reason', 'log_base')}
                         for r in results if r['status'] not in ('PASS', 'BLOCKED')]))
    persist()
    with CoreMonitor(output, args) as monitor:
        for row in matrix.schedule(manifest, args, output, frozen.FrozenArtifacts(epoch),
                telemetry=lambda stats: frozen.write_json(output / 'scheduler.json', stats)):
            results.append(row)
            if stop and row['status'] not in ('PASS', 'BLOCKED'):
                args.stop_event.set()
            persist()
            print(output.name, row['status'], row['item_id'], row['reason'], flush=True)
    persist(True)
    return all(r['status'] == 'PASS' for r in results if r['status'] != 'BLOCKED'), monitor


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--cores', type=int, default=30)
    p.add_argument('--ram-gib', type=int, default=90)
    p.add_argument('--disk-reserve-gib', type=int, default=32)
    p.add_argument('--sample-only', action='store_true')
    p.add_argument('--lifecycle-gate', action='store_true',
                   help='run all 24 lifecycle configurations without topology sampling')
    p.add_argument('--enable-lifecycle', action='store_true',
                   help='include the 24 TC254 lifecycle items (real control; no llsc-pair substitution)')
    p.add_argument('--only-item', action='append', default=[],
                    help='restrict to these item_id values (engineering smoke; repeatable)')
    p.add_argument('--only-tc', type=int, action='append', default=[],
                   help='restrict to testcase numbers (repeatable)')
    p.add_argument('--exact-selection', action='store_true',
                   help='run every selected topology in the sample gate')
    p.add_argument('--smoke-rounds', type=int,
                   help='override rounds for engineering smoke only; never a formal PASS')
    p.add_argument('--weights-from', type=Path,
                   help='previous measured per-topology core-weights.json')
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('Docker ubcc-dev:ubuntu20.04 required')
    if not 17 <= args.cores <= len(os.sched_getaffinity(0)):
        p.error('core budget must fit local affinity and largest topology')
    args.slots = args.cores
    # The thread cap cannot bind before the core budget (minimum weight is one).
    args.jobs = args.checker_jobs = args.cores
    args.ram_gib = min(args.ram_gib, base.legacy.available_ram_gib())
    output = frozen.repo_path(args.output)
    output.mkdir(parents=True, exist_ok=False)
    selected, blocked = items(args.enable_lifecycle or args.lifecycle_gate)
    if args.lifecycle_gate:
        selected = [i for i in selected if i['tc'] == 254]
        blocked = []
    if args.only_item:
        wanted = set(args.only_item)
        selected = [i for i in selected if i['item_id'] in wanted]
        if not selected:
            p.error('no selected item matches --only-item')
    if args.only_tc:
        selected = [i for i in selected if i['tc'] in args.only_tc]
        if not selected:
            p.error('no selected item matches --only-tc')
    if args.only_item or args.only_tc:
        blocked = []
    if args.smoke_rounds:
        if args.smoke_rounds < 1:
            p.error('--smoke-rounds must be positive')
        for item in selected:
            item['rounds'] = args.smoke_rounds
    if args.weights_from:
        measured = json.loads(frozen.repo_path(args.weights_from).read_text())
        if any(measured['samples'].get(t, 0) < 3 for t in base.TOPOS):
            p.error('at least three CPU measurements required for every topology')
        for item in selected:
            item['slots'] = max(1, math.ceil(measured['peak_cores'][item['topo']] * 1.15))
    names = ['build/ARM/gem5.opt', 'build/streaming_order_checker']
    names += ['build/bin/' + n for n in ('ubio', 'networksim', 'barrier_manager')]
    names += sorted({i['workload'] for i in selected})
    artifacts = {name: frozen.sha256(frozen.ROOT / name) for name in names}
    source = frozen.source_snapshot()
    epoch = dict(status='PASS', source=source, artifacts=artifacts, identity=dict(
        source_sha256=source['sha256'], binary_sha256=frozen.digest_json(artifacts),
        model_sha256=frozen.model_snapshot()['sha256']))
    frozen.write_json(output / 'plan.json', dict(total=len(selected)+len(blocked), runnable=len(selected), blocked=len(blocked),
        historical_ha_items=202, added_ha_token_negative_counterparts=3,
        cores=args.cores, thread_ceiling=args.jobs, watchdog_sample_sec=5,
        watchdog_stall_sec=120, initial_weights={t: next((i['slots'] for i in selected if i['topo'] == t), 17) for t in base.TOPOS},
        weights_source=str(args.weights_from) if args.weights_from else 'conservative process-count bootstrap',
        full_weights='ceil(sample per-topology peak busy cores * 1.15)',
        scratch='real disk', prior_passes_reused=0,
        smoke_rounds=args.smoke_rounds, only_items=args.only_item))
    ok, monitor = run(output / 'sample', selected if args.lifecycle_gate or args.exact_selection
                      else sample_items(selected), [], args, epoch, True)
    if not ok or args.sample_only:
        return int(not ok)
    if any(not monitor.samples[t] for t in base.TOPOS):
        raise RuntimeError('missing measured topology core weights')
    for item in selected:
        item['slots'] = max(1, math.ceil(monitor.weights[item['topo']] * 1.15))
    ok, _ = run(output / 'full', selected, blocked, args, epoch, False)
    return int(not ok)


if __name__ == '__main__':
    raise SystemExit(main())
