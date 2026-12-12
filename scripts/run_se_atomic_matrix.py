#!/usr/bin/env python3
"""Docker-only M1 R2 runner. A matrix item is exactly one run_multi invocation."""
import argparse
import concurrent.futures
import csv
import hashlib
import itertools
import json
import os
from pathlib import Path
import re
import signal
import socket
import subprocess
import sys
import time
import uuid
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bounded_logs as logs

ROOT = Path(__file__).resolve().parents[1]
# Capabilities of the prebuilt R2 workloads, not a Cartesian topology product.
TC_TOPOS = {tc: frozenset(('2n1s', '8n1s')) for tc in range(241, 249)}
TC_TOPOS.update({246: frozenset(('2n1s', '8n1s', '2n2s')),
                 247: frozenset(('8n1s',)),
                 248: frozenset(('2n1s', '8n1s', '2n2s'))})
TC_TOPOS.update({tc: frozenset(('2n1s',)) for tc in range(249, 254)})
TC_TOPOS[255] = frozenset(('8n1s',))
RAM_GIB = {'2n1s': 8, '8n1s': 24, '2n2s': 12}


def supported(tc, topo):
    return topo in TC_TOPOS.get(tc, ())


def resources(item):
    nodes, sockets = map(int, re.fullmatch(r'(\d+)n(\d+)s', item['topo']).groups())
    return dict(slots=nodes + nodes * sockets + 1, ram_gib=RAM_GIB[item['topo']])


def selection(text, choices=None):
    values = []
    for part in text.split(','):
        match = re.fullmatch(r'(\d+)(?:\.\.|-)(\d+)', part)
        values.extend(map(str, range(int(match[1]), int(match[2]) + 1)) if match else [part])
    if not values or len(set(values)) != len(values) or (choices and set(values) - set(choices)):
        raise argparse.ArgumentTypeError('invalid/duplicate selection: ' + text)
    return values


def filters(args):
    arms = []
    for arm in selection(args.arms or 'ubcc,ha-vi', ('ubcc', 'ha-vi', 'vanilla', 'optimized')):
        arms.extend(('vanilla', 'optimized') if arm == 'ubcc' else (arm,))
    if len(set(arms)) != len(arms):
        raise ValueError('overlapping UBCC arm selections')
    topos = selection(args.topos, ('1n1s', '2n1s', '8n1s', '2n2s', '8n2s')) if args.topos else None
    tcs = set(map(int, selection(args.tcs, map(str, range(241, 256))))) if args.tcs else None
    entries = selection(args.entries or 'lse,llsc', ('lse', 'llsc'))
    seeds = set(map(int, selection(args.seeds))) if args.seeds else None
    return lambda item: (item['arm'] in arms and item.get('historical_entry',
                         {'llsc-legacy':'lse','llsc-token':'llsc'}.get(item['entry'],item['entry'])) in entries
                         and (not topos or item['topo'] in topos)
                         and (not tcs or item['tc'] in tcs)
                         and (seeds is None or item['seed'] in seeds))


def item_id(item):
    base = '{group}-{topo}-tc{tc}-{arm}-{entry}-s{seed}-t{threads}'.format(**item)
    return base + item.get('variant', '')


def item_contract(item):
    """Entry is a historical label, never the execution-mode contract."""
    if item['tc'] in (249, 253):
        mapping = {'lse': ('legacy', 'legacy-exclusive', 'llsc-legacy'),
                   'llsc': ('token', 'token-pair', 'llsc-token')}
        historical = item.get('historical_entry', {'llsc-legacy': 'lse',
                              'llsc-token': 'llsc'}.get(item['entry'], item['entry']))
        if historical not in mapping:
            raise ValueError('unknown LL/SC historical entry')
        mode, contract, entry = mapping[historical]
        if item.get('llsc_mode', mode) != mode or item.get('contract', contract) != contract:
            raise ValueError('historical entry/mode/contract mismatch')
        return dict(llsc_mode=mode, contract=contract, entry=entry,
                    historical_entry=historical, barrier_mask_kind='node')
    invalidation = item['tc'] in (250, 251, 252, 255)
    mode = item.get('llsc_mode', 'legacy' if invalidation else
                    ('token' if item['entry'] == 'llsc' or item['tc'] == 244 else 'legacy'))
    contract = item.get('contract', ('token-cancel-safety' if mode == 'token' else
                       'legacy-cache-invalidation') if invalidation else
                       ('token-pair' if mode == 'token' else 'legacy-exclusive'))
    if mode not in ('legacy', 'token') or contract not in (
            'legacy-cache-invalidation', 'token-cancel-safety', 'token-pair', 'legacy-exclusive'):
        raise ValueError('invalid mode/contract')
    if contract.startswith('legacy') != (mode == 'legacy'):
        raise ValueError('mode/contract mismatch')
    return dict(llsc_mode=mode, contract=contract, barrier_mask_kind='node')


def expand(args):
    selected = filters(args)
    # The old C/1n1s group was unlaunchable: 168 - 18 = 150 valid items/seed.
    groups = [('A', '2n1s', range(241, 247), 1, 1000),
              ('A', '2n1s', [248], 1, 1000),
              ('B', '8n1s', range(241, 249), 1, 1000),
              ('D', '8n1s', [242, 247], 4, 100),
              ('E', '2n2s', [246, 248], 1, 100),
              ('F', '2n1s', [250, 251, 252, 253], 1, 1000),
              ('G', '8n1s', [255], 1, 1000),
              ('H', '2n1s', [249], 1, 100000)]
    result = []
    for group, topo, cases, threads, rounds in groups:
        for tc, arm, entry, seed in itertools.product(
                cases, ('vanilla', 'optimized', 'ha-vi'), ('lse', 'llsc'),
                map(int, selection(args.seeds or '101'))):
            item = dict(group=group, topo=topo, tc=tc, arm=arm, entry=entry,
                        seed=seed, threads=threads, rounds=args.rounds or rounds)
            if not supported(tc, topo) or not selected(item):
                continue
            item['index'] = len(result)
            item.update(item_contract(item))
            item['item_id'] = item_id(item)
            item.update(resources(item))
            result.append(item)
    return result


def read_records(path):
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as error:
        raise ValueError(f'cannot read resume metadata {path}: {error}') from error
    if isinstance(data, dict):
        data = next((data[key] for key in ('items', 'results', 'manifest')
                     if key in data), [data])
    if not isinstance(data, list) or any(not isinstance(row, dict) for row in data):
        raise ValueError('expected item records in ' + str(path))
    return data


def resume_plan(args):
    """Use the old identity/parameters/index, never its random run ID or index alone.

    Aggregate files can lag per-item results after interruption. Any recorded
    PASS wins over stale FAIL/pending metadata. Carried PASS records are persisted
    in the new output as well, so a second resume cannot lose them.
    """
    source = args.resume.resolve()
    if not source.is_dir():
        raise ValueError('resume directory does not exist: ' + str(source))
    manifest_path = source / 'manifest.json'
    original = read_records(manifest_path) if manifest_path.is_file() else None
    paths = [source / name for name in ('results.json', 'matrix_item.json', 'result.json')]
    paths += sorted(source.glob('*/matrix_item.json')) + sorted(source.glob('*/result.json'))
    previous = {}
    fields = ('group', 'topo', 'tc', 'arm', 'entry', 'seed', 'threads')
    for row in (original or []) + [row for path in paths if path.is_file()
                                  for row in read_records(path)]:
        identity = row.get('item_id')
        if all(key in row for key in fields):
            canonical = item_id(row)
            if identity and identity != canonical:
                raise ValueError('inconsistent resume item identity: ' + str(identity))
            identity = canonical
        if not identity:
            raise ValueError('resume record has no stable item identity')
        old = previous.get(identity, {})
        if old.get('rounds') is not None and row.get('rounds', old['rounds']) != old['rounds']:
            raise ValueError('conflicting resume rounds for ' + identity)
        merged = dict(old, **row)
        merged['item_id'] = identity
        if old.get('status') == 'PASS':
            merged = dict(merged, **old)
        previous[identity] = merged
    if original is None:
        if not previous:
            raise ValueError('resume directory contains no manifest or item records')
        # Without a manifest only recorded items are recoverable. Never invent
        # default-seed/default-round items which were not in the original run.
        original = list(previous.values())
    selected = filters(args)
    manifest, pending, carried, failed, invalid = [], [], [], 0, 0
    for index, row in enumerate(original):
        identity = row.get('item_id') or item_id(row)
        item = dict(row, **previous.get(identity, {}))
        if not all(key in item for key in fields + ('rounds',)):
            raise ValueError('resume item lacks workload parameters: ' + identity)
        if not supported(item['tc'], item['topo']):
            invalid += 1
            continue
        if not selected(item):
            continue
        if args.rounds and args.rounds != item['rounds']:
            raise ValueError('resume cannot change rounds for ' + identity)
        # Only workload parameters belong in the manifest; old logs stay in the
        # carried result, not in pending items' new run metadata.
        spec = {key: item[key] for key in fields + ('rounds',)}
        spec.update(item_id=identity, index=row.get('index', index), **resources(spec))
        manifest.append(spec)
        if item.get('status') == 'PASS':
            carried.append(dict(item, **spec, resumed_from=str(source)))
        else:
            pending.append(spec)
            failed += item.get('status') in ('FAIL', 'TIMEOUT', 'ERROR')
    if len({item['item_id'] for item in manifest}) != len(manifest):
        raise ValueError('duplicate identities in resume manifest')
    return manifest, pending, carried, dict(source=str(source), excluded_invalid=invalid,
                                          failed=failed, pending=len(pending) - failed)


def available_ram_gib():
    """80% of available host RAM, bounded by remaining Docker cgroup RAM."""
    available = next(int(line.split()[1]) * 1024
                     for line in Path('/proc/meminfo').read_text().splitlines()
                     if line.startswith('MemAvailable:'))
    for limit_path, used_path in (
            ('/sys/fs/cgroup/memory.max', '/sys/fs/cgroup/memory.current'),
            ('/sys/fs/cgroup/memory/memory.limit_in_bytes',
             '/sys/fs/cgroup/memory/memory.usage_in_bytes')):
        try:
            limit = int(Path(limit_path).read_text())
            used = int(Path(used_path).read_text())
        except (OSError, ValueError):
            continue
        available = min(available, max(0, limit - used))
    return int(available * 0.8 / 2**30)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def stop_group(proc):
    for sig, grace in ((signal.SIGTERM, 5), (signal.SIGKILL, 5)):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=grace)
        except subprocess.TimeoutExpired:
            continue
        if sig == signal.SIGKILL:
            break
        # Kill orphaned descendants even when the shell has already exited.


def execute(item, args, output, artifacts):
    run_id = args.run_prefix + '-' + item['item_id'] + '-' + uuid.uuid4().hex[:10]
    log_base = output / run_id
    log_base.mkdir()
    # Socket-only IPC belongs on tmpfs, not Docker's often space-limited
    # writable layer. The short, random name also fits sockaddr_un.sun_path.
    ipc = Path(os.environ.get('E2E_MATRIX_IPC_ROOT', '/dev/shm')) / ('m1ipc-' + uuid.uuid4().hex[:24])
    env = dict(os.environ, E2E_RUN_ID=run_id, LOG_BASE=str(log_base),
               E2E_IPC_DIR=str(ipc), GEM5_BIN=str(args.gem5_bin),
               E2E_NO_LISTENERS='1',
               M1_PREBUILT_DIR=str(args.artifacts), EP_SE_PRIMITIVES='1',
               EP_SE_TEST_ROUNDS=str(item['rounds']), M1_ROUNDS=str(item['rounds']),
               M1_THREADS_PER_NODE=str(item['threads']), M1_ENTRY=item['entry'],
               M1_SEED=str(item['seed']), M1_SESSION_ID=str(uuid.uuid4().int % (2**62) + 1),
                M1_LLSC_MODE=item['llsc_mode'], M1_CONTRACT=item['contract'],
                M1_BARRIER_MASK_KIND=item['barrier_mask_kind'],
               M1_FAULT_PROFILE='r2' if item['tc'] == 248 else 'none',
               EP_HA_PROFILE='ha-vi' if item['arm'] == 'ha-vi' else 'ubcc',
               UBCC_POLICY='naive' if item['arm'] == 'vanilla' else 'spill',
               UBCC_BATCH_RS='0' if item['arm'] == 'vanilla' else '1',
               EP_SILENT_UPGRADE='0' if item['arm'] == 'vanilla' else '1',
               EP_DIRECT_FWD='0', EP_CPU_MODEL='timing',
               EP_GEM5_OPTS='--direct-fwd=0 --silent-upgrade=' + ('0' if item['arm'] == 'vanilla' else '1'),
                TIMEOUT_SEC=str(args.timeout))
    nodes, sockets = map(int, re.fullmatch(r'(\d+)n(\d+)s', item['topo']).groups())
    env.update(M1_TC=str(item['tc']), M1_NUM_NODES=str(nodes), M1_NUM_SOCKETS=str(sockets))
    # Legacy SE regressions historically embedded SE_ROUNDS in the ELF. The
    # updated workload reads this per-run argument instead (same ELF all arms).
    cmd = ['bash', 'tests/e2e/run_multi.sh', '--' + item['topo'], str(item['tc'])]
    record = dict(item, run_id=run_id, log_base=str(log_base), ipc_dir=str(ipc),
                  command=cmd, binaries=artifacts, hostname=socket.gethostname())
    record['environment'] = {key: env[key] for key in (
        'M1_LLSC_MODE', 'M1_CONTRACT', 'M1_BARRIER_MASK_KIND', 'EP_SE_PRIMITIVES', 'EP_SE_TEST_ROUNDS', 'M1_ENTRY',
        'M1_TC', 'M1_NUM_NODES', 'M1_NUM_SOCKETS', 'M1_SEED', 'M1_SESSION_ID')}
    record.update(llsc_mode=env['M1_LLSC_MODE'], se_primitives=env['EP_SE_PRIMITIVES'],
                  num_nodes=nodes, num_sockets=sockets)
    print('[MATRIX-MODE] ' + json.dumps(dict(item_id=item['item_id'], **record['environment'])), flush=True)
    workload = args.artifacts / f'tc{item["tc"]}_{item["topo"]}.elf'
    record['workload_sha256'] = sha256(workload)
    (log_base / 'matrix_item.json').write_text(json.dumps(record, indent=2) + '\n')
    start = time.monotonic()
    try:
        with (log_base / 'runner.log').open('w') as stream:
            proc = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=stream,
                                    stderr=subprocess.STDOUT, start_new_session=True)
            try:
                code = proc.wait(timeout=args.timeout)
                timed_out = False
            except subprocess.TimeoutExpired:
                stop_group(proc)
                code, timed_out = 124, True
        verification = log_base / f'verify_tc{item["tc"]}.log'
        evidence = logs.verifier(verification, item['tc'])
        success = code == 0 and evidence['passed']
        reason = 'verified + clean child/PeerExit shutdown' if success else (
            'item deadline exceeded' if timed_out else
            evidence['failed'] or 'runner exit=' + str(code) + '; see runner.log')
        failure = failure_metadata(log_base, item['tc'], timed_out)
        record.update(failure)
        if not success and failure['fatal_message']:
            reason = failure['fatal_message']
        elif not success and failure['first_failed_child']:
            reason = f'{failure["first_failed_child"]} exit={failure["child_exit_code"]}; ' + reason
        if any(sha256(path) != digest for path, digest in artifacts.items()):
            success, reason = False, 'build artifact changed during matrix'
        if sha256(workload) != record['workload_sha256']:
            success, reason = False, 'prebuilt workload changed during item'
        record.update(status='PASS' if success else 'FAIL', reason=reason, exit_code=code)
    except Exception as error:
        record.update(status='FAIL', reason=f'{type(error).__name__}: {error}', exit_code=125)
        record.update(failure_metadata(log_base, item['tc'], False))
    record['elapsed_sec'] = round(time.monotonic() - start, 3)
    temp = log_base / 'result.json.tmp'
    temp.write_text(json.dumps(record, indent=2) + '\n')
    temp.replace(log_base / 'result.json')
    return record


def failure_metadata(log_base, tc, timed_out=False):
    """Keep raw fatal/child provenance; the trailing `Logs:` is not a cause."""
    data = dict(failure_stage='timeout' if timed_out else None, first_failed_child=None,
                child_exit_code=None, fatal_file=None, fatal_line=None, fatal_message=None,
                watchdog_status=None, verify_executed=(log_base / f'verify_tc{tc}.log').is_file())
    exits = sorted(log_base.glob('child_status*/*.exit'), key=lambda p: (p.stat().st_mtime_ns, str(p)))
    data['child_exit_codes'] = {}
    for path in exits:
        value = logs.small_text(path, 4096).strip()
        data['child_exit_codes'][path.stem] = int(value) if value.lstrip('-').isdigit() else value
        if value != '0' and data['first_failed_child'] is None:
            data.update(first_failed_child=path.stem, child_exit_code=data['child_exit_codes'][path.stem])
    watchdog = log_base / f'watchdog_tc{tc}.json'
    if watchdog.is_file():
        try:
            state = logs.small_json(watchdog)
            data['watchdog_status'] = state.get('status', state.get('classification'))
        except ValueError:
            data['watchdog_status'] = 'invalid_json'
    # Search failed child's raw logs first, then the rest; never runner boilerplate.
    paths = sorted(log_base.glob('*/stderr.log')) + sorted(log_base.glob('*/stdout.log'))
    child = data['first_failed_child'] or ''
    paths.sort(key=lambda p: not (('gem5' in child and 'node' + child.split('node')[-1] in str(p)) or
                                 ('ubio' in child and child[5:] in str(p))))
    for path in paths:
        hit = logs.first_fatal(path)
        if hit:
            hit['fatal_file'] = hit['fatal_file'] or str(path.relative_to(log_base))
            data.update(hit)
        if data['fatal_message']:
            break
    if data['fatal_message']:
        pass # scanner retains the first matched token, not another word in context
    elif data['first_failed_child']:
        data['failure_stage'] = 'child_exit'
    elif data['verify_executed']:
        data['failure_stage'] = 'verify'
    return data


def persist(output, manifest, results, plan=None):
    ordered = sorted(results, key=lambda r: r['index'])
    counts = {state: sum(r['status'] == state for r in ordered) for state in ('PASS', 'FAIL')}
    summary = dict(total=len(manifest), completed=len(results), pending=len(manifest)-len(results),
                   counts=counts, failing_set=[dict(item_id=r['item_id'], reason=r['reason'])
                                                for r in ordered if r['status'] != 'PASS'])
    if plan is not None:
        summary['plan'] = plan
    for filename, data in (('results.json', ordered), ('summary.json', summary)):
        temp = output / (filename + '.tmp')
        temp.write_text(json.dumps(data, indent=2) + '\n')
        temp.replace(output / filename)
    columns = ['item_id', 'group', 'topo', 'tc', 'arm', 'entry', 'seed', 'threads', 'rounds',
               'status', 'reason', 'exit_code', 'elapsed_sec', 'run_id', 'log_base', 'ipc_dir']
    with (output / 'results.csv').open('w', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, extrasaction='ignore')
        writer.writeheader()
        writer.writerows(ordered)
    return summary


def schedule(manifest, args, output, artifacts):
    """Admit before submission: workers never wait while holding partial slots."""
    pending, active = list(manifest), {}
    used_slots = used_ram = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.jobs) as pool:
        while pending or active:
            for item in list(pending):
                if len(active) >= args.jobs:
                    break
                weight = resources(item)
                if (used_slots + weight['slots'] > args.slots
                        or used_ram + weight['ram_gib'] > args.ram_gib):
                    continue
                active[pool.submit(execute, item, args, output, artifacts)] = weight
                pending.remove(item)
                used_slots += weight['slots']
                used_ram += weight['ram_gib']
            if not active:
                raise ValueError('no pending item fits the slot/RAM budget')
            done, _ = concurrent.futures.wait(active, return_when=concurrent.futures.FIRST_COMPLETED)
            for future in done:
                weight = active.pop(future)
                used_slots -= weight['slots']
                used_ram -= weight['ram_gib']
                yield future.result()


def parser():
    p = argparse.ArgumentParser(description=__doc__, epilog=(
        'R2: 150 valid items/seed (the former 18 C/1n1s items are excluded). '
        'Resume keeps original item IDs, indices, rounds and seeds; filters only narrow the old manifest. '
        'manifest.json contains all selected valid items; pending_manifest.json contains only items to run. '
        'plan.json and summary.json record skipped PASS and resource budgets. '
        'Slots/RAM are admission estimates, not CPU affinity or hard memory isolation.'))
    p.add_argument('--jobs', type=int, default=1, help='simultaneous independent items')
    p.add_argument('--slots', type=int, default=390,
                   help='total weighted service slots: 2n1s=5, 8n1s=17, 2n2s=7 (default 390)')
    p.add_argument('--ram-gib', type=int,
                   help='total estimated RAM budget; default 80%% of available host/cgroup RAM; '
                        '2n1s=8, 8n1s=24, 2n2s=12 GiB/item')
    p.add_argument('--arms', help='default ubcc,ha-vi; ubcc expands vanilla+optimized')
    p.add_argument('--topos', help='filter R2 groups, comma separated; default all R2 topologies')
    p.add_argument('--tcs', help='filter R2 cases, e.g. 241..255 or 241,242; TC254 is NOT_DEFINED')
    p.add_argument('--entries', help='default lse,llsc')
    p.add_argument('--seeds', help='default 101; resume preserves original seeds')
    p.add_argument('--rounds', type=int,
                   help='override group rounds (100/1000/100000); fresh runs also honor '
                        'EP_SE_TEST_ROUNDS; resume preserves and cannot change original rounds')
    p.add_argument('--shard', default='1/1', help='1-based i/N, applied to stable filtered manifest')
    p.add_argument('--timeout', type=int, default=7200, help='whole item wall-clock seconds, includes startup/shutdown')
    p.add_argument('--gem5-bin', type=Path, default=Path(os.environ.get('GEM5_BIN', ROOT / 'build/ARM/gem5.opt')))
    p.add_argument('--expected-gem5-sha256', help='reject a different build on remote shards')
    p.add_argument('--artifacts', type=Path, default=ROOT / 'build/m1/workloads')
    p.add_argument('--output', type=Path, help='new/empty output directory; JSON + CSV + per-item logs')
    p.add_argument('--resume', type=Path,
                    help='existing output directory: preserve its items/rounds/seeds and skip all recorded PASS')
    p.add_argument('--items-file', type=Path, help='explicit JSON item list; never expand to additional cases')
    p.add_argument('--run-prefix', default='r2-' + time.strftime('%Y%m%d-%H%M%S'))
    p.add_argument('--dry-run', action='store_true', help='write manifest without launching items')
    return p


def main():
    p = parser()
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('run inside Docker ubcc-dev:ubuntu20.04; no host fallback')
    if args.rounds is None:
        try:
            args.rounds = 0 if args.resume else int(os.environ.get('EP_SE_TEST_ROUNDS', '0'))
        except ValueError:
            p.error('EP_SE_TEST_ROUNDS must be an integer')
    if args.jobs < 1 or args.timeout < 1 or not 0 <= args.rounds <= 1000000:
        p.error('jobs/timeout must be positive; rounds must be 1..1000000 or 0 (plan default)')
    if args.ram_gib is None:
        args.ram_gib = available_ram_gib()
    if args.slots < 1 or args.ram_gib < 1:
        p.error('slots/ram-gib must be positive')
    try:
        if args.resume:
            manifest, pending, results, resume_info = resume_plan(args)
        else:
            if args.items_file:
                manifest = read_records(args.items_file)
                allowed = {(item['topo'], item['tc']) for item in expand(args)}
                if any((item['topo'], item['tc']) not in allowed for item in manifest):
                    raise ValueError('explicit item is unsupported or outside selected filters')
                if len({item_id(item) for item in manifest}) != len(manifest):
                    raise ValueError('duplicate explicit items')
                for index, item in enumerate(manifest):
                    item.update(item_contract(item))
                    item.update(index=index, item_id=item_id(item), **resources(item))
                    if args.rounds:
                        item['rounds'] = args.rounds
            else:
                manifest = expand(args)
            pending = manifest
            results, resume_info = [], None
        if not manifest:
            raise ValueError('no applicable R2 items (atomic TCs require >=2 nodes; '
                             'TC254 is NOT_DEFINED; TC247/255 require 8n)')
        match = re.fullmatch(r'([1-9][0-9]*)/([1-9][0-9]*)', args.shard)
        if not match or int(match[1]) > int(match[2]):
            raise ValueError('shard must be 1-based i/N, i <= N')
        i, n = map(int, match.groups())
        manifest = [item for item in manifest if item['index'] % n == i - 1]
        identities = {item['item_id'] for item in manifest}
        pending = [item for item in pending if item['item_id'] in identities]
        results = [item for item in results if item['item_id'] in identities]
        for item in pending:
            item.update(item_contract(item))
            weight = resources(item)
            if weight['slots'] > args.slots or weight['ram_gib'] > args.ram_gib:
                raise ValueError(f'{item["item_id"]} needs {weight["slots"]} slots / '
                                 f'{weight["ram_gib"]} GiB; increase --slots/--ram-gib')
    except (ValueError, argparse.ArgumentTypeError) as error:
        p.error(str(error))
    args.gem5_bin = args.gem5_bin.resolve()
    args.artifacts = args.artifacts.resolve()
    output = (args.output or ROOT / 'logs' / (args.run_prefix + '-' + uuid.uuid4().hex[:8])).resolve()
    if args.resume and (output == args.resume.resolve() or args.resume.resolve() in output.parents):
        p.error('resume output must be a NEW directory outside the source run')
    if output.exists() and any(output.iterdir()):
        p.error('output directory must be new/empty')
    output.mkdir(parents=True, exist_ok=True)
    (output / 'manifest.json').write_text(json.dumps(manifest, indent=2) + '\n')
    (output / 'pending_manifest.json').write_text(json.dumps(pending, indent=2) + '\n')
    plan = dict(total=len(manifest), skipped_pass=len(results), to_run=len(pending),
                shard=args.shard, jobs=args.jobs, slots=args.slots, ram_gib=args.ram_gib,
                resume=resume_info)
    (output / 'plan.json').write_text(json.dumps(plan, indent=2) + '\n')
    persist(output, manifest, results, plan)
    print(f'matrix items={len(manifest)} skipped(PASS)={len(results)} '
          f'to-run(failed+pending)={len(pending)} shard={args.shard} jobs={args.jobs} '
          f'slots={args.slots} ram-gib={args.ram_gib} output={output}', flush=True)
    if resume_info:
        print(f'resume source={resume_info["source"]} '
              f'excluded-invalid={resume_info["excluded_invalid"]}', flush=True)
    if args.dry_run or not pending:
        return 0
    artifacts = {}
    for path in (args.gem5_bin, ROOT / 'build/bin/ubio', ROOT / 'build/bin/networksim'):
        if not path.is_file() or not os.access(path, os.X_OK):
            p.error('missing executable: ' + str(path))
        artifacts[str(path)] = sha256(path)
    if args.expected_gem5_sha256 and artifacts[str(args.gem5_bin)] != args.expected_gem5_sha256:
        p.error('GEM5_BIN SHA256 differs from the frozen build')
    for item in pending:
        path = args.artifacts / f'tc{item["tc"]}_{item["topo"]}.elf'
        if not path.is_file():
            p.error('missing prebuilt workload: ' + str(path))
    (output / 'build.json').write_text(json.dumps(artifacts, indent=2) + '\n')
    for result in schedule(pending, args, output, artifacts):
        results.append(result)
        persist(output, manifest, results, plan)
        print(f'[{len(results)}/{len(manifest)}] {result["status"]} {result["item_id"]}: {result["reason"]}', flush=True)
    print(json.dumps(persist(output, manifest, results, plan), ensure_ascii=False, indent=2))
    return int(any(r['status'] != 'PASS' for r in results))


if __name__ == '__main__':
    sys.exit(main())
