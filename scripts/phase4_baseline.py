#!/usr/bin/env python3
"""Docker-only, bounded real Tigon application three-arm functional baseline.

PASS means all P4 evidence is present, NOT merely that a guest committed twice.
Current upstream YCSB lacks a full-value oracle and message-delivery timestamps:
successful execution therefore remains BLOCKED_EVIDENCE, never acceptance PASS.
"""
import argparse
import concurrent.futures
from collections import Counter, deque
import hashlib
import json
import os
from pathlib import Path
import re
import resource
import shutil
import signal
import subprocess
import threading
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / 'configs/phase4/arm_manifest.json'
EP_DEBT = ('ordinary_pending', 'order_children', 'pending_fences', 'pending_clear',
           'pending_publication', 'pending_release', 'pending_order_ack', 'store_queue_depth')
UB_DEBT = ('outstanding', 'tombstones', 'resident_waiters', 'pending_requesters')
HOME_DEBT = ('ordinary_pending', 'clear_pending', 'permission_pending', 'publication_pending',
             'atomic_result_ack_pending', 'fence_pending', 'fence_response_pending')
CPU_DEBT = ('cpu_pending_atomics', 'pending_release', 'result_ack_streams')
ADAPTER_DEBT = ('pending_requests', 'pending_grants', 'pending_clear', 'pending_publication',
                'pending_install', 'pending_fences', 'pending_release', 'pending_order_ack',
                'store_queue', 'pending_outputs', 'pending_controls', 'result_ack_streams')


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def save(path, data):
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + '\n')
    tmp.replace(path)


def fields(line):
    return {k: int(v) for k, v in re.findall(r'\b(\w+)=(-?\d+)\b', line)}


def zero(state, required):
    return bool(state) and all(state.get(k) == 0 for k in required)


def directory_bytes(root):
    total = 0
    for path in root.rglob('*'):
        try:
            if path.is_file():
                total += path.stat().st_size
        except FileNotFoundError:
            # Home receipts are atomically renamed from *.tmp while observing.
            # A disappeared name is not a failed simulation or missing receipt.
            continue
    return total


def cpu_zero(state):
    # Sequencer's final CPU-STATE is not UBAdapter's periodic CPU-STATE.
    # result_ack_streams belongs to the latter (and EP-STATE), not Sequencer.
    if state and state.get('final') == 1 and 'cpu_pending' in state:
        return zero(state, ('cpu_pending', 'cpu_pending_atomics', 'pending_release',
                            'pending_fences', 'pending_ll', 'pending_ordinary'))
    return zero(state, CPU_DEBT)


def validate_manifest(m):
    """A manifest is a frozen contract, not an arbitrary tuning interface."""
    assert set(m['arms']) == {'vanilla', 'optimized', 'ha-vi'}
    for name, arm in m['arms'].items():
        assert set(arm) - {'env'} <= set(m['authorized_arm_fields'])
        assert set(arm['env']) <= set(m['authorized_arm_fields'])
        assert arm['env'] == dict(EP_HA_PROFILE='ha-vi' if name == 'ha-vi' else 'ubcc',
            UBCC_POLICY='naive' if name == 'vanilla' else 'spill',
            UBCC_BATCH_RS='0' if name == 'vanilla' else '1',
            EP_SILENT_UPGRADE='0' if name == 'vanilla' else '1')
        assert arm['bloom_bytes'] == (0 if name == 'vanilla' else 61440)
        assert arm['schema'] == 'h64'  # R2 run_multi.sh, NOT TC134's special case
    assert m['effective_home_receipts'] == {
        'vanilla': dict(overflow_policy='naive', schema='h64'),
        'optimized': dict(overflow_policy='spill', schema='h64'),
        'ha-vi': dict(overflow_policy='naive', schema='Disabled')}
    assert m['common_env']['EP_ORDER_DOMAIN'] == 'wide-ISH'
    assert m['common_env']['M1_LLSC_MODE'] == 'token'
    assert m['common_env']['OURCC_CLEAR_PROFILE'] == 'ack'
    assert m['common_env']['EP_DIRECT_FWD'] == '0'


def guest_args(nodes, node, out, workload):
    return ['--id=%d' % node, '--servers=' + ';'.join('127.0.0.1:%d' % (19260+i) for i in range(nodes)),
        '--protocol=TwoPLPasha', '--threads=1', '--partition_num=%d' % nodes,
        '--use_cxl_transport=true', '--use_output_thread=false', '--enable_scc=false',
        '--scc_mechanism=NoOP', '--migration_policy=Clock', '--when_to_move_out=OnDemand',
        '--hw_cc_budget=2097152', '--pre_migrate=None', '--time_to_run=1', '--time_to_warmup=0',
        '--cxl_trans_entry_struct_size=1024', '--cxl_trans_entry_num=8', '--logtostderr=1',
        '--persist_latency=0', '--log_path=' + str(out / ('wal%d' % node)), '--wal_group_commit_time=100',
        '--keys=%d' % workload['keys_per_partition'], '--query=rmw',
        '--read_write_ratio=%d' % workload['read_write_ratio'], '--cross_ratio=%d' % workload['cross_ratio']]


def plan(m, nodes, arm, out, ipc, binary, gem5, seed, transactions):
    spec = m['arms'][arm]
    # Deliberate allowlist: no inherited secrets or model overrides enter children.
    env = dict(PATH='/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
               HOME='/tmp', LANG='C', LC_ALL='C', PYTHONHASHSEED='0')
    env.update(m['common_env'])
    env.update(spec['env'])
    env.update(UBCC_IPC_DIR=str(ipc), M1_SESSION_ID=str(int(uuid.uuid4().hex[:15], 16)),
               TIGON_TXNS=str(transactions), TIGON_SEED=str(seed))
    topo = out / 'topo.json'
    commands = {'network': [str(ROOT / 'build/bin/networksim'), str(topo), str(nodes), '1']}
    environments = {'network': dict(env)}
    for n in range(nodes):
        opts = dict(m['common_ubio'], bloom_bytes=spec['bloom_bytes'],
                    dir_overflow_policy=spec['env']['UBCC_POLICY'], batch_rs=int(spec['env']['UBCC_BATCH_RS']),
                    backstore_schema=spec['schema'], home_controller=spec['home_controller'], wait_bloom_ready=1)
        if arm == 'ha-vi':
            opts.update(ha_exact_bytes=min(134217728, (524288*8//nodes)*64),
                        ha_max_active=spec['ha_max_active'], ha_max_queue=spec['ha_max_queue'])
        commands['ubio-%d' % n] = [str(ROOT / 'build/bin/ubio'), '--node=%d' % n, '--socket=0',
            '--num-nodes=%d' % nodes, '--num-sockets=1'] + [
            '--%s=%s' % (k.replace('_', '-'), v) for k, v in sorted(opts.items())]
        commands['gem5-%d' % n] = [str(gem5), '--outdir=' + str(out / ('node%d' % n)),
            str(ROOT / 'configs/phase4/application_se.py'), '--node=%d' % n,
            '--binary=' + str(binary), '--num-nodes=%d' % nodes, '--num-sockets=1', '--messages=16', '--rounds=1']
        environments['ubio-%d' % n] = dict(env)
        environments['gem5-%d' % n] = dict(env, TIGON_BENCH_ARGS=json.dumps(guest_args(nodes, n, out, m['workload'])))
    return dict(commands=commands, environments=environments)


def normalized_plan(p):
    """Erase ONLY authorized arm differences. Runtime identities are paired already."""
    p = json.loads(json.dumps(p))
    for env in p['environments'].values():
        for k in ('EP_HA_PROFILE', 'UBCC_POLICY', 'UBCC_BATCH_RS', 'EP_SILENT_UPGRADE'):
            env.pop(k)
    flags = ('--bloom-bytes=', '--dir-overflow-policy=', '--batch-rs=', '--home-controller=',
             '--ha-exact-bytes=', '--ha-max-active=', '--ha-max-queue=')
    for name, cmd in p['commands'].items():
        if name.startswith('ubio-'):
            p['commands'][name] = [s for s in cmd if not s.startswith(flags)]
    return p


def actual_launch_audit(output, nodes):
    """Compare persisted Popen receipts, not just a freshly regenerated plan."""
    plans = []
    for arm in ('vanilla', 'optimized', 'ha-vi'):
        paths = list(output.glob('%dn1s-%s-s*/launch.json' % (nodes, arm)))
        if len(paths) != 1:
            return False
        path = paths[0]
        data = json.loads(path.read_text())
        data = {k: data[k] for k in ('commands', 'environments')}
        ipc = data['environments']['network']['UBCC_IPC_DIR']
        session = data['environments']['network']['M1_SESSION_ID']
        text = json.dumps(data).replace(str(path.parent), '<RUN>').replace(ipc, '<IPC>').replace(session, '<SESSION>')
        plans.append(normalized_plan(json.loads(text)))
    return plans[0] == plans[1] == plans[2]


def pair_audit(m, nodes, out, ipc, binary, gem5, seed, transactions):
    plans = [plan(m, nodes, arm, out, ipc, binary, gem5, seed, transactions) for arm in m['arms']]
    # Identical session ID for this *audit*, not for actual independent runs.
    for p in plans:
        for env in p['environments'].values():
            env['M1_SESSION_ID'] = '<session>'
    return all(normalized_plan(p) == normalized_plan(plans[0]) for p in plans)


class Observer:
    def __init__(self, path):
        self.path = path
        self.last = {}
        self.manifests = []
        self.errors = []
        self.counts = Counter()
        self.tail = deque(maxlen=80)
        self.truncated = False
        self.network_pending = {}
        self.p3_tail = deque(maxlen=20)

    def pump(self, pipe):
        keep = (b'STATE]', b'MANIFEST]', b'P3-', b'P4 ', b'P6 DRAIN', b'panic:', b'fatal:',
                b'P4-NODE5', b'P4-QUIESCENCE', b'POST-EXIT-DROP', b'PEER-EXIT-', b'UBADAPTER-EXIT', b'recv TERMINATE',
                b'Assertion', b'DSM SIM EXIT', b'UBCC-CONFIG', b'UBIO-FATAL', b'Traceback', b'Error:')
        size = 0
        try:
            with self.path.open('wb') as f:
                for raw in iter(pipe.readline, b''):
                    self.counts['raw_bytes'] += len(raw)
                    line = raw.decode(errors='replace')
                    if '[P3-' in line:
                        self.counts['p3_records'] += 1
                        self.p3_tail.append(line.strip())
                    if '[OUTER-ORDER]' in line or '[ORDER-' in line:
                        self.counts['order_records'] += 1
                    if 'fatal:' in line or 'panic:' in line or 'Assertion ' in line:
                        self.counts['fatal'] += 1
                    for tag in ('ORDER-STATE', 'UBCC-STATE', 'HOME-ORDER-STATE', 'NODE-STATE', 'CPU-STATE', 'EP-STATE'):
                        if '[' + tag + ']' in line:
                            self.last[tag] = dict(line=line.strip(), fields=fields(line))
                    if '[PROCESS-MANIFEST]' in line:
                        try:
                            self.manifests.append(json.loads(line.split('[PROCESS-MANIFEST]', 1)[1]))
                        except ValueError:
                            self.errors.append('invalid process manifest')
                    if '[P3-DEVICE]' in line:
                        d = fields(line)
                        self.counts['storage_completed'] += 1
                        expected = max(1, (d.get('bytes', 0)*10**12+380000000-1)//380000000 +
                                       (100000000 if re.search(r'op=(?:fsync|fdatasync)\b', line) else 0))
                        ok = (all(k in d for k in ('submit', 'start', 'complete', 'deadline', 'bytes', 'result', 'outstanding'))
                              and d['submit'] <= d['start'] <= d['complete'] == d['deadline']
                              and d['complete']-d['start'] == expected and 0 <= d['result'] < 2**63)
                        self.counts['storage_bad'] += int(not ok)
                        self.last['storage'] = d
                    trace = re.search(r'\[TRACE-PERF\] (\d+)\|\d+\|nsim\|(\d+)\|[^|]+\|(RECV|FWD)\|.*dst=(\d+)', line)
                    if trace:
                        tick, identity, event, dest = trace.groups()
                        key = (identity, dest)
                        if event == 'RECV':
                            self.counts['network_sample_receives'] += 1
                            self.network_pending.setdefault(key, deque()).append(int(tick))
                        else:
                            self.counts['network_sample_forwards'] += 1
                            pending = self.network_pending.get(key)
                            if pending:
                                delta = int(tick) - pending.popleft()
                                self.counts['network_matched'] += 1
                                self.counts['network_bad_latency'] += int(delta != 410000)
                            else:
                                self.counts['network_unmatched_forward'] += 1
                    if any(s in raw for s in keep) or (self.path.name == 'network.log' and b'[TRACE-PERF]' in raw):
                        self.tail.append(raw)
                        if size + len(raw) < (8 << 20):
                            f.write(raw)
                            size += len(raw)
                            f.flush()
                        else:
                            self.truncated = True
                f.write(b'\nP4 TERMINAL TAIL (duplicates are not extra events)\n')
                f.writelines(self.tail)
        except OSError as e:
            self.errors.append(str(e))
            for _ in iter(pipe.readline, b''):
                pass
        finally:
            pipe.close()


def inspect_node(out, n, txns, observers, exits):
    node = out / ('node%d' % n)
    guest = (node / 'guest.log').read_text(errors='replace') if (node / 'guest.log').exists() else ''
    error = (node / 'guest.err').read_text(errors='replace') if (node / 'guest.err').exists() else None
    g, u = observers.get('gem5-%d' % n), observers.get('ubio-%d' % n)
    final = {k: v['fields'] for k, v in (g.last if g else {}).items() if k != 'storage'}
    final.update({k: v['fields'] for k, v in (u.last if u else {}).items() if k != 'storage'})
    commits = [int(x) for x in re.findall(r'P6 TXN node=%d worker=0 committed=(\d+)' % n, guest)]
    requests = re.findall(r'P4 REQUEST node=%d id=(\d+) send_ns=(\d+)' % n, guest)
    returns = re.findall(r'P4 RETURN node=%d id=(\d+) response_ns=(\d+) commit=([01])' % n, guest)
    ordering = len(requests) == len(returns) > 0 and all(
        r[0] == s[0] and int(s[1]) <= int(r[1]) for s, r in zip(requests, returns))
    ring = re.findall(r'P6 RING_FINAL node=%d head=(\d+) tail=(\d+) count=(\d+) ready=(\d+)' % n, guest)
    try:
        drain = json.loads((node / 'drain.json').read_text()) if (node / 'drain.json').exists() else {}
    except (OSError, ValueError):
        drain = {'observation_error': 'unreadable drain.json'}
    wal = out / ('wal%d_group_commit.txt' % n)
    checks = dict(gem5_exit_zero=exits.get('gem5-%d' % n) == 0,
        ubio_exit_zero=exits.get('ubio-%d' % n) == 0,
        no_fatal=g is not None and not g.counts['fatal'] and u is not None and not u.counts['fatal'],
        guest_error_observed=error is not None and not re.search(r'Check failed:|terminate called|ERROR:|Aborted|SIGSEGV', error),
        commit_sequence=commits == list(range(1, txns+1)),
        request_return_balance=ordering,
        committed_returns=sum(int(r[2]) for r in returns) == txns,
        queue_empty=guest.count('P6 QUEUE node=%d remaining=0' % n) == 1,
        ring_drained=len(ring) == 1 and ring[0][0] == ring[0][1] and ring[0][2:] == ('0', '0'),
        wal_nonempty=wal.exists() and wal.stat().st_size > 0,
        global_drain=drain.get('global_drained') is True and drain.get('calls') == 1,
        ep_zero=zero(final.get('ORDER-STATE'), EP_DEBT), ubcc_zero=zero(final.get('UBCC-STATE'), UB_DEBT),
        home_zero=zero(final.get('HOME-ORDER-STATE'), HOME_DEBT),
        cpu_zero=cpu_zero(final.get('CPU-STATE')),
        adapter_zero=zero(final.get('EP-STATE'), ADAPTER_DEBT),
        node_final=final.get('NODE-STATE', {}).get('final') == 1,
        storage_model_checked=g is not None and g.counts['storage_completed'] > 0 and g.counts['storage_bad'] == 0
            and g.last.get('storage', {}).get('outstanding') == 0,
        final_environment=(node / 'final-environment.json').exists())
    if drain.get('p4_quiescence'):
        qpath = node/'quiescence.json'
        q = json.loads(qpath.read_text()) if qpath.exists() else {}
        checks['global_drain'] = (drain.get('global_drained') is True and
            isinstance(drain.get('calls'), int) and drain['calls'] >= 2 and
            q.get('passed') is True and q.get('drain_calls') == drain['calls'])
        checks['node_responsibilities_zero'] = final.get('NODE-STATE', {}).get('pending') == 0
    sim_log = (out / ('gem5-%d.log' % n)).read_text(errors='replace') if (out / ('gem5-%d.log' % n)).exists() else ''
    checks['guest_exit_zero'] = bool(re.search(r'DSM SIM EXIT exiting with last active thread context code 0\b', sim_log))
    return dict(checks=checks, requests=len(requests), returns=len(returns), committed=len(commits),
        input_trace=re.findall(r'P4 INPUT .*', guest),
        protocol_responsibilities=final, ring=ring, drain=drain,
        sim_seconds=drain.get('end_tick', 0)/10**12 if drain else None,
        last_observed_tick=max((s.get('tick', 0) for s in final.values()), default=0),
        wal_bytes=wal.stat().st_size if wal.exists() else None,
        full_value_oracle=dict(status='MISSING', reason='upstream YCSB perform_correctness_test is empty'),
        application_ordering=dict(request_le_response=ordering, send_delivery_response='MISSING_DELIVERY_IDENTITY'),
        storage=dict(status='MODEL_SELF_CHECK_ONLY', independent_calibration='MISSING',
                      counters=dict(g.counts) if g else {}))


def diagnostic_snapshot(out, observers, children, started):
    nodes = {}
    for name, child in children.items():
        if not name.startswith('gem5-'):
            continue
        n = int(name.split('-')[1])
        node = out / ('node%d' % n)
        stats = (node / 'stats.txt').read_text(errors='replace') if (node / 'stats.txt').exists() else ''
        wanted = ('simTicks', 'simInsts', 'simOps', 'hostSeconds', 'hostInstRate', 'finalTick')
        values = {key: re.findall(r'^' + key + r'\s+(\S+)', stats, re.M)[-1:]
                  for key in wanted}
        streams = {}
        for filename in ('guest.log', 'guest.err'):
            path = node / filename
            text = path.read_text(errors='replace') if path.exists() else ''
            streams[filename] = dict(bytes=path.stat().st_size if path.exists() else None,
                tail=text.splitlines()[-25:], requests=text.count('P4 REQUEST'),
                returns=text.count('P4 RETURN'), committed=text.count('P6 TXN'))
        obs = observers[name]
        nodes[str(n)] = dict(pid=child.pid, stats=values, guest=streams,
            states=dict(obs.last), p3_tail=list(obs.p3_tail), counters=dict(obs.counts))
    return dict(wall_seconds=time.monotonic()-started, nodes=nodes)


def execute(a, m, nodes, arm, output, artifacts):
    out = output / ('%dn1s-%s-s%d' % (nodes, arm, a.seed))
    out.mkdir()
    ipc = Path('/dev/shm') / ('p4-' + uuid.uuid4().hex[:20])
    ipc.mkdir()
    p = plan(m, nodes, arm, out, ipc, a.binary, a.gem5, a.seed, a.transactions)
    if getattr(a, 'quiescence', False):
        qdir = out / 'quiescence-ipc'
        qdir.mkdir()
        for env in p['environments'].values():
            env['P4_QUIESCENCE_DIR'] = str(qdir)
    save(out / 'launch.json', dict(p, cwd=str(ROOT), arm=arm, nodes=nodes,
        artifacts=artifacts, cpu_affinity=sorted(os.sched_getaffinity(0)),
        docker_image=os.environ.get('P4_DOCKER_IMAGE', 'UNRECORDED')))
    save(out / 'topo.json', dict(num_nodes=nodes, num_sockets=1,
        links=[[i, 0, j, 0, m['network_latency_ps']] for i in range(nodes) for j in range(i+1, nodes)]))
    children, observers, threads = {}, {}, []
    errors = []
    started = time.monotonic()
    stage_observed = {}
    try:
        for name, cmd in p['commands'].items():
            child = subprocess.Popen(cmd, cwd=ROOT, env=p['environments'][name],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            children[name] = child
            obs = observers[name] = Observer(out / (name + '.log'))
            t = threading.Thread(target=obs.pump, args=(child.stdout,))
            t.start()
            threads.append(t)
            save(out / 'pids.json', {n: c.pid for n, c in children.items()})
        deadline = started + a.timeout
        next_sample = started + 5
        diagnostic_sec = getattr(a, 'diagnostic_sec', 0)
        next_diagnostic = started + diagnostic_sec if diagnostic_sec else float('inf')
        pending_diagnostic = None
        while any(c.poll() is None for n, c in children.items() if n.startswith('gem5-')):
            if getattr(a, 'diagnostic_sec', 0):
                for n in range(nodes):
                    node = out / ('node%d' % n)
                    err = (node / 'guest.err').read_text(errors='replace') if (node / 'guest.err').exists() else ''
                    guest = (node / 'guest.log').read_text(errors='replace') if (node / 'guest.log').exists() else ''
                    markers = dict(main='RW_RATIO = ', ycsb_initialized='ycsb initialization finished',
                        dsm_attached='cxlalloc initialized for thread 0', workers_started='Coordinator starts to run',
                        worker_entered='Executor 0 starts.', coordinator_exit='Coordinator exits.')
                    markers.update(request='P4 REQUEST', transaction='P6 TXN')
                    for label, marker in markers.items():
                        key = '%d:%s' % (n, label)
                        if key not in stage_observed and marker in err + guest:
                            matches = [line for line in (err + guest).splitlines() if marker in line]
                            stage_observed[key] = dict(first_observed_wall_seconds=time.monotonic()-started,
                                guest_line=matches[0], observation='1s host poll; stdout may be buffered, not event wall timestamp')
                            save(out / 'initialization-stages.json', stage_observed)
            if time.monotonic() >= deadline:
                raise TimeoutError('wall deadline; tick growth is not progress')
            if any(c.poll() not in (None, 0) for c in children.values()):
                raise RuntimeError('child nonzero exit')
            if children['network'].poll() is not None:
                raise RuntimeError('network service exited prematurely')
            if any(o.errors or o.counts['fatal'] for o in observers.values()):
                raise RuntimeError('observation error or fatal')
            if time.monotonic() >= next_diagnostic:
                for name, c in children.items():
                    if name.startswith('gem5-') and c.poll() is None:
                        os.kill(c.pid, signal.SIGUSR1)  # built-in stats dump, no stats reset
                pending_diagnostic = time.monotonic() + 1
                next_diagnostic = time.monotonic() + diagnostic_sec
            if pending_diagnostic is not None and time.monotonic() >= pending_diagnostic:
                with (out / 'diagnostic-60s.jsonl').open('a') as f:
                    f.write(json.dumps(diagnostic_snapshot(out, observers, children, started)) + '\n')
                pending_diagnostic = None
            no_request_stop = getattr(a, 'no_request_stop', 0)
            if no_request_stop and time.monotonic()-started >= no_request_stop:
                snapshot = diagnostic_snapshot(out, observers, children, started)
                if not any(d['guest']['guest.log']['requests'] for d in snapshot['nodes'].values()):
                    save(out / 'no-request-stop.json', snapshot)
                    raise TimeoutError('initialization diagnostic: no request within %ds; no deadlock inference' % no_request_stop)
            if time.monotonic() >= next_sample:
                # Consistency-state counters, not ticks, are the progress receipt.
                snapshot = dict(wall_seconds=time.monotonic()-started,
                    states={name: dict(o.last) for name, o in observers.items()},
                    exits={name: c.poll() for name, c in children.items()})
                with (out / 'progress.jsonl').open('a') as f:
                    f.write(json.dumps(snapshot) + '\n')
                next_sample = time.monotonic() + 5
            used = directory_bytes(out)
            # 64MiB guard before the requested 512MiB limit (poll overshoot remains explicit).
            if used > (448 << 20) or shutil.disk_usage(out).free < a.reserve_mib << 20:
                raise RuntimeError('run budget or disk reserve exceeded')
            time.sleep(1)
        deadline = time.monotonic()+20
        while all(c.poll() == 0 for n, c in children.items() if n.startswith('gem5-')) and any(
                c.poll() is None for n, c in children.items() if n.startswith('ubio-')) and time.monotonic() < deadline:
            time.sleep(1)
    except Exception as e:
        errors.append(type(e).__name__ + ': ' + str(e))
    finally:
        before = {n: c.poll() for n, c in children.items()}
        # Only exact PIDs created by this run; ps before and after are retained.
        for stage in ('before', 'after'):
            try:
                with (out / ('processes-' + stage + '.txt')).open('w') as f:
                    subprocess.run(['ps', '-eo', 'pid,args'], stdout=f, check=True)
            except Exception as e:
                errors.append('ps: ' + str(e))
            if stage == 'before':
                for c in reversed(list(children.values())):
                    if c.poll() is None:
                        os.kill(c.pid, signal.SIGKILL)
                    c.wait()
                for t in threads:
                    t.join()
        shutil.rmtree(ipc)
    node_data = {str(n): inspect_node(out, n, a.transactions, observers, before) for n in range(nodes)}
    if getattr(a, 'quiescence', False):
        for n in range(nodes):
            path = out / ('node%d' % n) / 'quiescence.json'
            q = json.loads(path.read_text()) if path.exists() else {}
            node_data[str(n)]['quiescence'] = q
            node_data[str(n)]['checks']['sim_time_quiescence'] = (
                q.get('passed') is True and q.get('local_pending') == 0 and
                q.get('all_peer_pending_zero') is True and q.get('home_zero') is True and
                q.get('network_zero') is True and q.get('aligned_cuts') is True)
    if getattr(a, 'diagnostic_sec', 0):
        save(out / 'diagnostic-final.json', diagnostic_snapshot(out, observers, children, started))
    arm_checks = []
    net = observers.get('network')
    nm = net.manifests[0] if net and len(net.manifests) == 1 else {}
    arm_checks.append(nm.get('num_nodes') == nodes and nm.get('num_sockets') == 1
        and nm.get('max_pending') == 65536 and nm.get('argv') == p['commands']['network'])
    for n in range(nodes):
        o = observers.get('ubio-%d' % n)
        manifest = o.manifests[0] if o and len(o.manifests) == 1 else {}
        spec = m['arms'][arm]
        expected = dict(m['common_ubio'], bloom_bytes=spec['bloom_bytes'])
        effective = m['effective_home_receipts'][arm]
        resident = manifest.get('resident_dir', {})
        arm_checks.append(bool(manifest) and all(resident.get(k) == expected[k] for k in
            ('bloom_bytes', 'sram_bytes', 'ways', 'set_bits', 'pa_bits', 'sharers_bits', 'epoch_bits'))
            and manifest.get('overflow_policy') == effective['overflow_policy']
            and manifest.get('batch_rs') == int(spec['env']['UBCC_BATCH_RS'])
            and manifest.get('home_controller') == spec['home_controller']
            and manifest.get('schema') == effective['schema'])
        cfg = out / ('node%d' % n) / 'config.json'
        config_ok = False
        if cfg.exists():
            try:
                config = json.loads(cfg.read_text())
            except (OSError, ValueError):
                config = {}
                errors.append('unreadable config.json node=%d' % n)
            backends = []
            def walk(obj):
                if isinstance(obj, dict):
                    if obj.get('type') == 'EPBackend': backends.append(obj)
                    for value in obj.values(): walk(value)
                elif isinstance(obj, list):
                    for value in obj: walk(value)
            walk(config)
            config_ok = len(backends) == 1 and all(b.get('ha_endpoint_profile') == spec['env']['EP_HA_PROFILE']
                and b.get('silent_upgrade') == bool(int(spec['env']['EP_SILENT_UPGRADE']))
                and b.get('direct_fwd') is False and b.get('clear_profile') == 'ack' for b in backends)
        arm_checks.append(config_ok)
        final_env = out / ('node%d' % n) / 'final-environment.json'
        if final_env.exists():
            try:
                actual_env = json.loads(final_env.read_text())
            except (OSError, ValueError):
                actual_env = {}
                errors.append('unreadable final environment node=%d' % n)
            expected_env = p['environments']['gem5-%d' % n]
            arm_checks.append(all(actual_env.get(k) == v for k, v in expected_env.items())
                and actual_env.get('P3_PERSISTENT_DEVICE') == '1'
                and actual_env.get('P3_SYSCALL_ALLOW') == str(out / ('node%d' % n) / 'syscalls.allow'))
        else:
            arm_checks.append(False)
    errors.extend(e for o in observers.values() for e in o.errors)
    functional = not errors and all(arm_checks) and all(all(d['checks'].values()) for d in node_data.values())
    result = dict(schema_version=1, arm=arm, nodes=nodes, sockets=1, seed=a.seed, workload='ycsb',
        transactions_per_worker=a.transactions, formal_roi=False, qps=None, passed=False,
        status='BLOCKED_EVIDENCE' if functional else 'FAIL', functional_checks_passed=functional,
        missing_evidence=m['missing_acceptance_evidence'], errors=errors,
        arm_receipts_match=bool(arm_checks) and all(arm_checks),
        paired_plan_authorized_only=pair_audit(m, nodes, out, ipc, a.binary, a.gem5, a.seed, a.transactions),
        per_node=node_data, wall_seconds=time.monotonic()-started, exits_before_cleanup=before,
        counts={key: sum(d[key] for d in node_data.values()) for key in ('requests', 'returns', 'committed')},
        initialization_stages=stage_observed,
        exits_after_cleanup={n: c.returncode for n, c in children.items()},
        network=dict(status='NO_INTER_NODE_LINK_NA' if nodes == 1 else 'UNCALIBRATED',
            configured_latency_ps=m['network_latency_ps'], independent_calibration='MISSING',
            sample_model_self_check=dict(observers['network'].counts) if 'network' in observers else {},
            process_manifest=observers['network'].manifests if 'network' in observers else [],
            lifecycle='persistent service intentionally stopped after guests; never treated as exit=0'),
        observers={n: dict(counters=dict(o.counts), last=o.last, truncated=o.truncated,
                          manifests=o.manifests) for n, o in observers.items()},
        artifacts=artifacts, output=str(out))
    if not result['paired_plan_authorized_only']:
        result.update(status='FAIL', functional_checks_passed=False)
    result['disk_bytes'] = directory_bytes(out)
    if result['disk_bytes'] >= 512 << 20:
        result.update(status='FAIL', functional_checks_passed=False)
        result['errors'].append('512MiB run limit exceeded')
    save(out / 'result.json', result)
    print(json.dumps({k: result[k] for k in ('arm', 'nodes', 'status', 'functional_checks_passed', 'wall_seconds', 'errors', 'output')}), flush=True)
    return result


def main():
    if not Path('/.dockerenv').exists():
        raise SystemExit('Docker ubcc-dev:ubuntu20.04 required; no host fallback')
    # Children inherit kernel hard limits. Avoid unsafe preexec_fn in a threaded
    # campaign, which can deadlock before exec while holding a Python lock.
    resource.setrlimit(resource.RLIMIT_FSIZE, (32 << 20, 32 << 20))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    p = argparse.ArgumentParser(__doc__)
    p.add_argument('--out', type=Path, required=True)
    p.add_argument('--nodes', default='1,2,8')
    p.add_argument('--arms', default='vanilla,optimized,ha-vi')
    p.add_argument('--seed', type=int, default=901)
    p.add_argument('--transactions', type=int, default=2)
    p.add_argument('--timeout', type=int, default=600)
    p.add_argument('--diagnostic-sec', type=int, default=0,
                   help='wall interval for SIGUSR1 stats + bounded P3/guest snapshots; 0 disables')
    p.add_argument('--no-request-stop', type=int, default=0,
                   help='stop initialization diagnostic if still no observed requests at this wall bound')
    p.add_argument('--quiescence', action='store_true',
                   help='require P4 isolated exit-hook binary and sim-time quiescence receipts')
    p.add_argument('--jobs', type=int, choices=range(1, 10), default=1,
                   help='bounded concurrent runs; container CPU/RAM limits are required')
    p.add_argument('--reserve-mib', type=int, default=2048)
    p.add_argument('--binary', type=Path, default=ROOT / 'build/phase4/bench_ycsb.elf')
    p.add_argument('--gem5', type=Path, default=ROOT / 'build/phase4/gem5-validate.fast')
    a = p.parse_args()
    a.binary, a.gem5, a.out = a.binary.resolve(), a.gem5.resolve(), a.out.resolve()
    nodes, arms = list(map(int, a.nodes.split(','))), a.arms.split(',')
    if not nodes or set(nodes)-{1, 2, 8} or len(set(nodes)) != len(nodes) or not arms or set(arms)-{'vanilla', 'optimized', 'ha-vi'} or len(set(arms)) != len(arms):
        p.error('unique nodes 1,2,8 and arms vanilla,optimized,ha-vi required')
    if a.transactions < 1 or a.timeout < 1 or a.reserve_mib < 2048 or a.seed < 0:
        p.error('positive transactions/timeout, reserve>=2048MiB, seed>=0 required')
    m = json.loads(MANIFEST.read_text())
    validate_manifest(m)
    files = [a.binary, a.gem5, ROOT / 'build/bin/ubio', ROOT / 'build/bin/networksim',
             ROOT / 'build/phase4/build.json', MANIFEST, Path(__file__),
             ROOT / 'configs/phase4/application_se.py', ROOT / 'configs/dsm_smoke.py',
              ROOT / 'apps/tigon/sim_config.py', ROOT / 'configs/phase3/syscall_manifest.json']
    if a.quiescence:
        files.append(ROOT / 'configs/phase4/quiescence.py')
    files += sorted((ROOT / 'gem5/configs').rglob('*.py'))
    missing = [str(f) for f in files if not f.is_file()]
    if missing:
        p.error('missing artifacts: ' + ', '.join(missing))
    artifacts = {str(f.relative_to(ROOT)) if f.is_relative_to(ROOT) else str(f): sha(f) for f in files} if hasattr(Path, 'is_relative_to') else {str(f): sha(f) for f in files}
    build = json.loads((ROOT / 'build/phase4/build.json').read_text())
    if build.get('binary_sha256') != sha(a.binary):
        p.error('P4 seed overlay build receipt does not match guest binary')
    if shutil.disk_usage(a.out.parent).free < (a.reserve_mib + a.jobs * 512) << 20:
        p.error('insufficient disk reserve')
    a.out.mkdir(exist_ok=False)
    frozen = a.out / 'harness'
    frozen.mkdir()
    for f in (Path(__file__), ROOT / 'configs/phase4/application_se.py', MANIFEST,
              ROOT / 'apps/tigon/sim_config.py'):
        shutil.copy2(f, frozen / f.name)
    if a.quiescence:
        shutil.copy2(ROOT/'configs/phase4/quiescence.py', frozen/'quiescence.py')
    save(a.out / 'campaign.json', dict(nodes=nodes, arms=arms, seed=a.seed, transactions=a.transactions,
        timeout=a.timeout, jobs=a.jobs, diagnostic_sec=a.diagnostic_sec, no_request_stop=a.no_request_stop,
        run_limit_mib=512, file_limit_mib=32, reserve_mib=a.reserve_mib,
        artifacts=artifacts, manifest=m))
    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=a.jobs) as pool:
        futures = [pool.submit(execute, a, m, n, arm, a.out, artifacts) for n in nodes for arm in arms]
        for future in concurrent.futures.as_completed(futures):
            results.append(future.result())
            save(a.out / 'results.json', results)
    # Trace equality is necessary even with identical launch args: catch time-seeded apps.
    for n in nodes:
        group = [r for r in results if r['nodes'] == n]
        actual_inputs_equal = actual_launch_audit(a.out, n)
        paired_complete = len(group) == 3
        equal = len(group) == 3 and all(d['input_trace'] for r in group for d in r['per_node'].values()) and all(
            [d['input_trace'] for d in r['per_node'].values()] ==
            [d['input_trace'] for d in group[0]['per_node'].values()] for r in group)
        for r in group:
            r['paired_input_traces_equal'] = equal
            r['actual_launch_authorized_only'] = actual_inputs_equal
            # A single-arm initialization diagnosis has no paired verdict. Do
            # not overwrite its successful execution gates with a matrix FAIL.
            if paired_complete and (not equal or not actual_inputs_equal):
                r.update(status='FAIL', functional_checks_passed=False)
            r['paired_verdict'] = 'CHECKED' if paired_complete else 'NOT_APPLICABLE_INCOMPLETE_ARM_SELECTION'
            save(Path(r['output']) / 'result.json', r)
    save(a.out / 'results.json', results)
    save(a.out / 'summary.json', dict(passed=all(r['passed'] for r in results),
        counts=dict(Counter(r['status'] for r in results)), runs=[dict(arm=r['arm'], nodes=r['nodes'],
        status=r['status'], functional_checks_passed=r['functional_checks_passed'], output=r['output']) for r in results]))
    return 0 if all(r['passed'] for r in results) else 1


if __name__ == '__main__':
    raise SystemExit(main())
