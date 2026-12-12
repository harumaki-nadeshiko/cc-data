"""Bounded ARM/UBCC integration run; no Phase-1/2 files are modified."""
import argparse
from collections import Counter, deque
import gzip
import hashlib
import json
import os
from pathlib import Path
from marker_analysis import collect_run
import re
import subprocess
import threading
import time
import resource
import shutil

ROOT = Path(__file__).resolve().parents[2]
assert Path('/.dockerenv').exists(), 'Docker required'
# P6 benchmark runs must use the frozen validate build, not the P3 default.
DEFAULT_BENCH_GEM5 = ROOT / 'build/tigon/stability-study/gem5-validate.fast'
EXPECTED_BENCH_GEM5_SHA256 = (
    '25ceda152e41e2f167760e090c2d8be6da35bc9ce367f35487a02be1bf1efaff')
p = argparse.ArgumentParser()
p.add_argument('--nodes', type=int, choices=range(1, 9), required=True)
p.add_argument('--sockets', type=int, choices=(1, 2), default=1,
               help='sockets per node; 2 builds two CHI/EP/UBIO planes per node')
p.add_argument('--timeout', type=int, default=300)
p.add_argument('--workload', choices=('components', 'ycsb', 'tpcc'), default='components')
p.add_argument('--debug-flags', default='')
p.add_argument('--debug-start', type=int, default=0)
p.add_argument('--debug-end', type=int, default=0)
p.add_argument('--raw-log', action='store_true')
p.add_argument('--gdb', action='store_true')
p.add_argument('--gdb-script', default='apps/tigon/fault.gdb')
p.add_argument('--binary', type=Path, help='diagnostic guest ELF override')
p.add_argument('--gem5', type=Path, help='isolated simulator override; recorded by SHA')
p.add_argument('--ubio', type=Path, help='task-private UBIO override; recorded by SHA')
p.add_argument('--ru-combine', type=int, choices=(0,1), default=1)
p.add_argument('--ru-hnf-combine', type=int, choices=(0,1), default=None,
               help='directed interoperability test: independent requester HNF policy')
p.add_argument('--profile', choices=('ubcc','ha-vi'), default='ubcc')
p.add_argument('--fault-rules', default='', help='explicit isolated wire fault rules')
p.add_argument('--fault-req-id', type=int, default=None, help='directed fault rule child identity')
p.add_argument('--ru-peer-version', type=int, choices=(0,1), default=1,
               help='explicit peer capability contract; 0 selects HNF old-wire split before admission')
p.add_argument('--drain', action='store_true', help='invoke and require global gem5 drain after guest exit')
p.add_argument('--transactions', type=int, default=2, help='successful transactions per worker; functional bound, no ROI')
p.add_argument('--phase-markers', action='store_true', help='observe phase/transaction work-item boundaries')
p.add_argument('--evidence', action='store_true', help='bounded full order evidence; default streamed counters only')
p.add_argument('--file-limit-mib', type=int, default=128)
p.add_argument('--run-limit-mib', type=int, default=512)
p.add_argument('--reserve-mib', type=int, default=2048)
p.add_argument('--outdir', type=Path, default=None, help='private run root; default build/tigon')
p.add_argument('--ycsb-cross-ratio', type=int, choices=range(101), default=None,
               help='functional coverage override; 100 forces cross-partition transactions')
p.add_argument('--tpcc-neworder-dist', type=int, default=10,
               help='TPC-C new-order cross-partition distribution; varies repeat order')
p.add_argument('--tpcc-payment-dist', type=int, default=15,
               help='TPC-C payment cross-partition distribution; varies repeat order')
a = p.parse_args()
if a.transactions < 1: p.error('--transactions must be positive')
if min(a.file_limit_mib,a.run_limit_mib,a.reserve_mib)<1:p.error('budgets must be positive')
if min(a.tpcc_neworder_dist,a.tpcc_payment_dist)<1:p.error('TPC-C distributions must be positive')
if a.nodes*a.sockets > 32:p.error('nodes*sockets must not exceed 32 planes')
full_evidence=a.evidence or os.environ.get('EP_ORDER_EVIDENCE')=='1'
if shutil.disk_usage(ROOT).free < (a.reserve_mib+a.run_limit_mib)*(1<<20):
    p.error('insufficient disk reserve for bounded run')
gem5 = (ROOT / 'build/ARM/gem5.opt' if a.workload == 'components'
        else DEFAULT_BENCH_GEM5)
if a.gem5:
    gem5 = a.gem5.resolve()
elif a.workload != 'components':
    if not gem5.is_file():
        p.error('frozen P6 benchmark gem5 missing: %s' % gem5)
    digest = hashlib.sha256(gem5.read_bytes()).hexdigest()
    if digest != EXPECTED_BENCH_GEM5_SHA256:
        p.error('frozen P6 benchmark gem5 SHA mismatch: %s != %s'
                % (digest, EXPECTED_BENCH_GEM5_SHA256))
binary = ROOT / ('build/tigon/components.elf' if a.workload == 'components' else 'build/tigon/bench_' + a.workload + '.elf')
ubio_binary=a.ubio.resolve() if a.ubio else ROOT/'build/bin/ubio'
if a.binary: binary = a.binary.resolve()
if not binary.is_file(): p.error('guest ELF missing: %s' % binary)
run_root = a.outdir.resolve() if a.outdir else ROOT / 'build/tigon'
run_root.mkdir(parents=True, exist_ok=True)
out = run_root / ('sim-%dn%ds-%d' % (a.nodes, a.sockets, time.time_ns()))
out.mkdir(parents=True)
ipc, order = out / 'ipc', out / 'order'
ipc.mkdir(); order.mkdir()
env = {k: v for k, v in os.environ.items() if not k.startswith(
    ('EP_', 'M1_', 'E2E_', 'UBCC_', 'OURCC_', 'DSM_', 'TIGON_'))}
env.update(DSM_SEGMENT_BYTES=str(128 << 20), UBCC_IPC_DIR=str(ipc),
    M1_SESSION_ID=str(time.time_ns()), EP_SE_PRIMITIVES='1', EP_OUTER_ORDER='1',
    EP_ORDER_DOMAIN='wide-ISH', M1_LLSC_MODE='token', EP_SILENT_UPGRADE='0',
    EP_DIRECT_FWD='0', EP_HA_PROFILE='ubcc', OURCC_CLEAR_PROFILE='ack')
if full_evidence:env['EP_ORDER_EVIDENCE_ROOT']=str(order)
env['TIGON_TXNS'] = str(a.transactions)
env['TIGON_DSM_SOCKETS'] = str(a.sockets)
env['EP_HA_PROFILE']=a.profile
env['UBCC_RU_COMBINE']=str(a.ru_combine if a.profile=='ubcc' else 0)
env['P6_RU_PEER_VERSION']=str(a.ru_peer_version)
if a.ru_peer_version==0: env['TIGON_RU_HNF_COMBINE']='0'
if a.ru_hnf_combine is not None:
    env['TIGON_RU_HNF_COMBINE']=str(a.ru_hnf_combine if a.profile=='ubcc' else 0)
env.pop('P6_FAULT_REQ_ID',None)
if a.fault_req_id is not None: env['P6_FAULT_REQ_ID']=str(a.fault_req_id)
if a.phase_markers: env['TIGON_PHASE_MARKERS'] = '1'
if a.drain: env['TIGON_DRAIN'] = '1'
planes = a.nodes * a.sockets
topo = out / 'topo.json'
topo.write_text(json.dumps(dict(num_nodes=a.nodes, num_sockets=a.sockets,
    links=[[i, 0, j, 0, 410000] for i in range(planes) for j in range(i+1, planes)])))
children, threads, commands = [], [], {}
observation_errors=[]
stream_evidence={}
def ubio_tag(n, s):
    return 'ubio-%d' % n if a.sockets == 1 else 'ubio-%d-%d' % (n, s)
def file_limits():
    limit=a.file_limit_mib*(1<<20)
    resource.setrlimit(resource.RLIMIT_FSIZE,(limit,limit))
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
def pump(pipe, path, filtered):
    terminal = deque(maxlen=120)
    panic_tail = 0
    evidence=dict(records=0,clear=0,clear_ack=0,bytes_seen=0)
    stream_evidence[path.name]=evidence
    device_events = (out/(path.stem+'-device.jsonl')).open('w') if a.phase_markers and path.name.startswith('gem5-') else None
    pc_events = (out/(path.stem+'-pc.jsonl')).open('w') if device_events else None
    pc_tick = None
    ubio_buckets = {} if a.phase_markers and path.name.startswith('ubio-') else None
    live = dict(last_wall=None, state={}, recovery={}, blocked=0)
    live_path=out/(path.stem+'-live.json')
    live_saved=0
    try:
      with path.open('wb') as f:
        count = 0
        for line in iter(pipe.readline, b''):
            evidence['bytes_seen']+=len(line)
            if any(tag in line for tag in (b'[ORDER-STATE]',b'[HOME-STATE]',b'[UBCC-STATE]',b'[HOME-ORDER-STATE]',b'[RU-RECOVERY]',b'[RU-RECOVERY-BLOCKED]')):
                tag=re.search(rb'\[([^\]]+)\]',line).group(1).decode()
                live['last_wall']=time.time()
                live['state'][tag]=line.decode(errors='replace').strip()
                if tag=='RU-RECOVERY':
                    phase=re.search(rb'phase=(\w+)',line)
                    if phase:
                        k=phase.group(1).decode();live['recovery'][k]=live['recovery'].get(k,0)+1
                if tag=='RU-RECOVERY-BLOCKED':live['blocked']+=1
                if time.monotonic()-live_saved>5:
                    tmp=live_path.with_suffix('.tmp');tmp.write_text(json.dumps(live));tmp.replace(live_path)
                    live_saved=time.monotonic()
            if b'[ORDER-' in line or b'[OUTER-ORDER]' in line:evidence['records']+=1
            if b'kind=clear home=' in line:evidence['clear']+=1
            if b'proof=ClearAck' in line:evidence['clear_ack']+=1
            if ubio_buckets is not None:
                stamp = re.search(rb'\btick=(\d+)', line)
                if not stamp and b'[TRACE-PERF]' in line:
                    stamp = re.search(rb'\[TRACE-PERF\] (\d+)\|', line)
                if stamp:
                    bucket = int(stamp.group(1)) // 100000000
                    tag = re.search(rb'\[([^\]]+)\]',line)
                    counts = ubio_buckets.setdefault(bucket,Counter())
                    counts[tag.group(1).decode() if tag else 'untagged'] += 1
            if pc_events and b'[P3-THREAD-SAMPLE]' in line:
                pc_tick = int(re.search(rb'tick=(\d+)',line).group(1))
            if pc_events and b'[P3-THREAD]' in line:
                fields = {k.decode():v.decode() for k,v in re.findall(rb'(\w+)=([^\s]+)',line)}
                fields['tick'] = pc_tick
                pc_events.write(json.dumps(fields)+'\n'); pc_events.flush()
            if device_events and b'[P3-DEVICE]' in line:
                fields = {k.decode(): v.decode() for k,v in re.findall(rb'(\w+)=([^\s]+)',line)}
                device_events.write(json.dumps(fields)+'\n'); device_events.flush()
            # Full evidence is opt-in; raw-log cannot accidentally persist it.
            if not full_evidence and any(k in line for k in (b'[ORDER-OBLIGATION]',b'[ORDER-ACCESS]',b'[OUTER-ORDER]',b'[ORDER-FENCE] phase=SNAPSHOT')):continue
            if b'panic:' in line or b'fatal:' in line: panic_tail = 90
            if panic_tail:
                terminal.append(line)
                panic_tail -= 1
            keep = (b'[ORDER-STATE]', b'[NODE-STATE]', b'[UBCC-STATE]', b'[HOME-STATE]', b'[HOME-TRANSPORT-STATE]', b'[P3-',
                    b'[ORDER-CPU-FENCE]', b'DSM SIM EXIT', b'P6 DRAIN',
                    b'panic:', b'fatal:', b'[Q1-DSM-MAP]', b'[UBCC-CONFIG]',
                    b'[EPBACKEND-MANIFEST]', b'[UBADAPTER-STARTUP]',
                    b'Port gem5_ubio', b'STEP5 Port enabled',
                    b'[UBIO-MANIFEST]', b'[P6-HAZARD', b'P6 SNAPSHOT', b'P6 RU CONFIG', b'[RU-',
                    b'Assertion', b'Traceback', b'Error:')
            if any(k in line for k in keep):
                terminal.append(line)
            if filtered and not panic_tail and not any(s in line for s in keep):
                continue
            if count < min(16<<20,a.file_limit_mib*(1<<20)//2):
                f.write(line); count += len(line)
        if count >= min(16<<20,a.file_limit_mib*(1<<20)//2):
            f.write(b'\nP6 LOG CAP: terminal evidence follows\n')
            f.writelines(terminal)
    except OSError as exc:
        observation_errors.append(str(exc))
        # Keep draining the pipe so a disk failure cannot strand a child writer.
        for _ in iter(pipe.readline,b''):pass
    finally:
        tmp=live_path.with_suffix('.tmp');tmp.write_text(json.dumps(live));tmp.replace(live_path)
        if device_events: device_events.close()
        if pc_events: pc_events.close()
        if ubio_buckets is not None:
            (out/(path.stem+'-event-buckets.json')).write_text(json.dumps(dict(
                bucket_ticks=100000000,scope='emitted timestamped log lines, possibly sampled; not unique requests',
                buckets=ubio_buckets),sort_keys=True)+'\n')
        pipe.close()
def launch(name, cmd, filtered=False):
    if name.startswith('gem5-') and a.gdb:
        cmd = ['gdb', '-q', '-batch', '-ex', 'set logging file '+str(out/(name+'.gdb.log')),
               '-ex', 'set logging overwrite on', '-ex', 'set logging on',
               '-x', ROOT/a.gdb_script, '--args'] + cmd
    commands[name] = list(map(str, cmd))
    child_env = dict(env)
    if a.phase_markers and name.startswith('gem5-'):
        child_env['P3_OBSERVE'] = '1'
    if name.startswith('gem5-') and a.workload != 'components':
        n = int(name.split('-')[1])
        arguments = ['--id=%d'%n, '--servers='+';'.join('127.0.0.1:%d'%(19260+i) for i in range(a.nodes)),
            '--protocol=TwoPLPasha', '--threads=1', '--partition_num=%d'%a.nodes,
            '--use_cxl_transport=true', '--use_output_thread=false', '--enable_scc=false',
            '--scc_mechanism=NoOP', '--migration_policy=Clock', '--when_to_move_out=OnDemand',
            '--hw_cc_budget=2097152', '--pre_migrate=None', '--time_to_run=1', '--time_to_warmup=0',
            '--cxl_trans_entry_struct_size=1024', '--cxl_trans_entry_num=8', '--logtostderr=1',
            '--persist_latency=0', '--log_path='+str(out/('wal%d'%n)), '--wal_group_commit_time=100']
        cross = a.ycsb_cross_ratio if a.ycsb_cross_ratio is not None else (50 if a.nodes == 2 else 0)
        arguments += (['--keys=16', '--query=rmw', '--read_write_ratio=50', '--cross_ratio=%d'%cross]
                      if a.workload == 'ycsb' else
                      ['--query=mixed', '--neworder_dist=%d'%a.tpcc_neworder_dist,
                       '--payment_dist=%d'%a.tpcc_payment_dist])
        child_env['TIGON_BENCH_ARGS'] = json.dumps(arguments)
        commands[name+'_guest'] = arguments
    c = subprocess.Popen(commands[name], cwd=ROOT, env=child_env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,preexec_fn=file_limits)
    with (out/'launches.jsonl').open('a') as launch_log:
        launch_log.write(json.dumps(dict(name=name,pid=c.pid,command=commands[name],wall_epoch=time.time()))+'\n')
    t = threading.Thread(target=pump, args=(c.stdout, out / (name+'.log'), filtered))
    t.start(); children.append((name, c)); threads.append(t)
    return c
checks, drain_metrics = {}, {}
business_mode=os.environ.get('P6_ACCEPTANCE_SCOPE')=='business_barrier'
business_barrier_passed=False
barrier_nodes=[]
barrier_released_nodes=[]
pre_barrier_failures=[]
from business_acceptance import CleanupRounds, memory_snapshot, oom_gate, node_snapshot, outstanding_records
cleanup_rounds=CleanupRounds()
cleanup_stop_reason=None
cleanup_observations=[]
arrival_snapshots={}
memory_samples=[memory_snapshot()] if business_mode else []
if business_mode:
    if a.workload=='components': raise RuntimeError('business barrier requires benchmark guest')
    barrier_dir=out/'barrier-observations';barrier_dir.mkdir()
    snapshot_dir=out/'responsibility-snapshots';snapshot_dir.mkdir()
    env['P6_SNAPSHOT_DIR']=str(snapshot_dir)
    env['M1_BARRIER_MASK_KIND']='node'
(out / 'environment.json').write_text(json.dumps(env, indent=2))
started = time.monotonic()
try:
    launch('network', [ROOT/'build/bin/networksim', topo, a.nodes, a.sockets])
    ubios = [launch(ubio_tag(n, s), [ubio_binary, '--node=%d'%n, '--socket=%d'%s,
        '--num-nodes=%d'%a.nodes, '--num-sockets=%d'%a.sockets, '--wait-bloom-ready=1'] +
        (['--fault-rules='+a.fault_rules] if a.fault_rules else []) +
        (['--home-controller=ha-vi'] if a.profile=='ha-vi' else []))
        for n in range(a.nodes) for s in range(a.sockets)]
    debug_args = (['--debug-flags='+a.debug_flags, '--debug-file=trace.log',
                   '--debug-start='+str(a.debug_start)] if a.debug_flags else [])
    if a.debug_end: debug_args += ['--debug-end='+str(a.debug_end)]
    guests = [launch('gem5-%d'%n, [gem5, '--outdir='+str(out/('node%d'%n))] + debug_args + [
        ROOT/'apps/tigon/sim_config.py', '--node=%d'%n, '--binary='+str(binary),
        '--num-nodes=%d'%a.nodes, '--num-sockets=%d'%a.sockets, '--messages=16', '--rounds=1'], not a.raw_log) for n in range(a.nodes)]
    deadline = time.monotonic() + a.timeout
    while time.monotonic() < deadline and any(c.poll() is None for c in guests):
        if business_mode:
            def marker(n,state):
                gp=out/('node%d'%n)/'guest.log'
                if not gp.exists():return False
                return bool(re.search(r'P6 BUSINESS BARRIER node=%d .*state=%s'%(n,state),gp.read_text(errors='replace')))
            barrier_nodes=[n for n in range(a.nodes) if marker(n,'enter')]
            barrier_released_nodes=[n for n in range(a.nodes) if marker(n,'released')]
            for n in barrier_nodes:
                if n not in arrival_snapshots:
                    arrival_snapshots[n]=node_snapshot(out,n)
                    (barrier_dir/('node%d.snapshot.json'%n)).write_text(json.dumps(arrival_snapshots[n],indent=2))
            if not business_barrier_passed and len(barrier_nodes)==a.nodes:
                for n in barrier_nodes:
                    gp=out/('node%d'%n)/'guest.log';ep=gp.with_name('guest.err')
                    text=gp.read_text() if gp.exists() else '';errors=ep.read_text() if ep.exists() else ''
                    seq=[int(x) for x in re.findall(r'P6 TXN node=%d worker=0 committed=(\d+)'%n,text)]
                    if seq!=list(range(1,a.transactions+1)):pre_barrier_failures.append('commit_sequence_node%d'%n)
                    if 'Coordinator exits.' not in errors:pre_barrier_failures.append('workers_not_joined_node%d'%n)
                    if a.workload=='tpcc' and errors.count('TPC-C consistency check passed!')!=2:pre_barrier_failures.append('oracle_node%d'%n)
                    if re.search(r'Check failed:|terminate called|ERROR:|Aborted|SIGSEGV',errors):pre_barrier_failures.append('guest_error_node%d'%n)
                memory_samples.append(memory_snapshot())
                if not oom_gate(memory_samples):pre_barrier_failures.append('oom_or_missing_cgroup_evidence')
                if pre_barrier_failures:break
                business_barrier_passed=True
            if business_barrier_passed:
                memory_samples.append(memory_snapshot())
                cleanup_observations.append(dict(round=cleanup_rounds.rounds+1,
                    nodes={n:node_snapshot(out,n) for n in range(a.nodes)}))
                if cleanup_rounds.step():
                    cleanup_stop_reason='CLEANUP_ROUND_LIMIT';break
        used=sum(f.stat().st_size for f in out.rglob('*') if f.is_file())
        if used>a.run_limit_mib*(1<<20) or shutil.disk_usage(ROOT).free<a.reserve_mib*(1<<20):
            observation_errors.append('run budget or disk reserve exceeded');break
        if observation_errors:break
        if any(c.poll() not in (None, 0) for c in guests) or any(c.poll() not in (None, 0) for c in ubios):
            break
        time.sleep(1)
    if business_mode:
        while all(c.poll()==0 for c in guests) and any(c.poll() is None for c in ubios):
            if cleanup_rounds.step():cleanup_stop_reason='CLEANUP_ROUND_LIMIT';break
            time.sleep(1)
    else:
        deadline = time.monotonic() + 20
        while all(c.poll() == 0 for c in guests) and any(c.poll() is None for c in ubios) and time.monotonic() < deadline:
            time.sleep(1)
finally:
    exits_before = {name: c.poll() for name, c in children}
    try:
        with (out/'processes-before.txt').open('w') as f:
            subprocess.run(['ps', '-eo', 'pid,args'], stdout=f, check=True)
    except (OSError,subprocess.CalledProcessError) as exc:
        observation_errors.append(str(exc))
        subprocess.run(['ps','-eo','pid,args'])
    for _, c in reversed(children):
        if c.poll() is None: c.kill()
        c.wait()
    try:
        with (out/'processes-after.txt').open('w') as f:
            subprocess.run(['ps', '-eo', 'pid,args'], stdout=f, check=True)
    except (OSError,subprocess.CalledProcessError) as exc:observation_errors.append(str(exc))
    for t in threads: t.join()
clear = set()
if any(s['clear'] for s in stream_evidence.values()):clear.add('kind=clear home=')
if any(s['clear_ack'] for s in stream_evidence.values()):clear.add('proof=ClearAck')
for f in order.glob('*.oev.gz'):
    try:
        with gzip.open(f, 'rt', errors='replace') as log:
            for line in log:
                for needle in ('kind=clear home=', 'proof=ClearAck'):
                    if needle in line: clear.add(needle)
                if len(clear) == 2: break
    except (EOFError, OSError):
        pass
for n in range(a.nodes):
    log = (out/('gem5-%d.log'%n)).read_text()
    guest = out/('node%d'%n)/'guest.log'
    err = out/('node%d'%n)/'guest.err'
    text = guest.read_text() if guest.exists() else ''
    states = re.findall(r'\[ORDER-STATE\].*', log)
    expected = 'TIGON COMPONENT PASS node=%d nodes=%d ring=16 full=2 next_key_abort=1 next_key_commit=1 value=21 offset_bounds=1' % (n, a.nodes)
    checks[str(n)] = dict(exit_zero=exits_before.get('gem5-%d'%n) == 0,
        ubio_exit=all(exits_before.get(ubio_tag(n, s)) == 0 for s in range(a.sockets)),
        exact_values=a.workload == 'components' and text.splitlines().count(expected) == 1,
        no_guest_error=err.exists() and not err.read_text(),
        no_fatal=not re.search(r'fatal:|panic:|Assertion .* failed', log),
        order_drained=bool(states) and all(k+'=0' in states[-1] for k in (
            'ordinary_pending', 'order_children', 'pending_fences', 'pending_clear',
            'pending_publication', 'pending_release', 'pending_order_ack', 'store_queue_depth')),
        node_final=bool(re.search(r'\[NODE-STATE\] controller=node node=%d final=1'%n, log)),
        clear_proof=len(clear) == 2,
        fence='[ORDER-CPU-FENCE] phase=RETURN' in log)
    ru_config=out/('node%d'%n)/'ru-config.json'
    effective=json.loads(ru_config.read_text()) if ru_config.exists() else {}
    checks[str(n)]['ru_config_effective'] = bool(effective.get('hnf')) and all(
        x['ru_combine']==bool(int(env.get('TIGON_RU_HNF_COMBINE',env['UBCC_RU_COMBINE']))) for x in effective.get('hnf',[]))
    socket_ok = []
    for s in range(a.sockets):
        path = out/(ubio_tag(n, s)+'.log')
        ubcc = re.findall(r'\[UBCC-STATE\].*', path.read_text()) if path.exists() else []
        terminal = re.findall(r'\[HOME-STATE\].*final=1.*', path.read_text()) if path.exists() else []
        if terminal: ubcc = terminal
        ok = bool(ubcc) and all(
            re.search(r'\b'+key+r'=0\b', ubcc[-1]) for key in (
                'outstanding', 'tombstones', 'resident_waiters', 'pending_requesters'))
        checks[str(n)]['ubcc_responsibilities_zero_s%d' % s] = ok
        socket_ok.append(ok)
    checks[str(n)]['ubcc_responsibilities_zero'] = all(socket_ok)
    if a.drain:
        drain_file = out/('node%d'%n)/'drain.json'
        drain_metrics[str(n)] = json.loads(drain_file.read_text()) if drain_file.exists() else {}
        trace_file = out/('node%d'%n)/'trace.log'
        if 'Drain' in a.debug_flags.split(',') and trace_file.exists():
            trace = trace_file.read_text()
            drain_metrics[str(n)]['manager_passes'] = len(re.findall(r'global: Trying to drain \d+ objects', trace))
            drain_metrics[str(n)]['manager_done'] = len(re.findall(r'global: Drain done\.', trace))
            drain_metrics[str(n)]['cpu_async_done'] = re.findall(r'system\.(cpu\d+): CPU done draining', trace)
        checks[str(n)]['global_drained'] = drain_metrics[str(n)].get('global_drained') is True
        checks[str(n)]['drain_once'] = drain_metrics[str(n)].get('calls') == 1 and log.count('P6 DRAIN END') == 1
    if a.workload != 'components':
        errors = err.read_text() if err.exists() else ''
        checks[str(n)]['no_guest_error'] = not re.search(r'Check failed:|terminate called|ERROR:|Aborted|SIGSEGV', errors)
        checks[str(n)]['exact_values'] = [int(x) for x in re.findall(r'P6 TXN node=%d worker=0 committed=(\d+)'%n, text)] == list(range(1, a.transactions+1))
        checks[str(n)]['coordinator_exit'] = 'Coordinator exits.' in errors
        checks[str(n)]['guest_exit_zero'] = 'code 0 ' in log and 'DSM SIM EXIT exiting with last active thread context' in log
        checks[str(n)]['fsync'] = bool(re.search(r'\[P3-.*(?:fdatasync|fsync)', log))
        wal = out/('wal%d_group_commit.txt'%n)
        checks[str(n)]['wal_nonempty'] = wal.exists() and wal.stat().st_size > 0
        checks[str(n)]['queue_empty'] = text.count('P6 QUEUE node=%d remaining=0'%n)==1
        if 'P6 RING_FINAL' in text:
            final_ring=re.findall(r'P6 RING_FINAL node=%d head=(\d+) tail=(\d+) count=(\d+) ready=(\d+)'%n,text)
            checks[str(n)]['ring_credit_drained']=len(final_ring)==1 and final_ring[0][0]==final_ring[0][1] and final_ring[0][2:]==('0','0')
        checks[str(n)]['metadata_rmw_report'] = 'mode=token-cas' in text
        if a.workload == 'tpcc': checks[str(n)]['consistency_twice'] = errors.count('TPC-C consistency check passed!') == 2
    if a.workload == 'components':
        if binary.name=='ru_line.elf':
            checks[str(n)]['exact_values']=text.count('P6 RU LINE PASS node=%d bytes=64 changed=7 value=167'%n)==1
            continue
        if n == 0:
            checks[str(n)]['ring_push_sequence'] = [int(x) for x in re.findall(r'TIGON RING node=0 push=(\d+)', text)] == list(range(1,17))
        if n == a.nodes-1:
            checks[str(n)]['ring_pop_sequence'] = [int(x) for x in re.findall(r'TIGON RING node=%d pop=(\d+)'%n, text)] == list(range(1,17))
        if binary.name == 'latch_probe.elf':
            checks[str(n)]['concurrent_latch_rounds'] = all(
                text.count('P6 LATCH node=%d round=%d %s=1'%(n,r,kind)) == 1
                for r in range(3) for kind in ('acquired','released'))
files = [gem5, ubio_binary, ROOT/'build/bin/networksim', binary, ROOT/'configs/dsm_smoke.py']
files += [f for f in (ROOT/'apps/tigon').glob('*') if f.is_file()]
receipt = dict(backend='ARM-gem5-CHI-EP-UBIO-UBCC-HA', scope='upstream-components' if a.workload == 'components' else 'benchmark-bringup-NOT-acceptance',
    evidence_mode='bounded-full' if full_evidence else 'stream-summary',stream_evidence=stream_evidence,
    observation_errors=observation_errors,file_limit_mib=a.file_limit_mib,run_limit_mib=a.run_limit_mib,
    workload=a.workload,
    cores_per_node=4 if a.workload == 'components' else 6, workers_per_node=1,
    transactions_per_worker=a.transactions, formal_roi=False, diagnostic_drain=a.drain,
    drain_metrics=drain_metrics,
    value_oracle='component-exact-values' if a.workload == 'components' else 'upstream-tpcc-consistency' if a.workload == 'tpcc' else 'commit-sequence-only-NOT-full-value-oracle',
    nodes=a.nodes, sockets_per_node=a.sockets, planes=planes,
    ru_combine_requested=a.ru_combine,ru_combine_effective=int(env['UBCC_RU_COMBINE']),profile=a.profile,
    passed=not observation_errors and all(all(v.values()) for v in checks.values()), checks=checks,
    exits_before_cleanup=exits_before, commands=commands, elapsed_seconds=time.monotonic()-started,
    sha256={str(f.relative_to(ROOT)): hashlib.sha256(f.read_bytes()).hexdigest() for f in files})
if a.phase_markers:
    receipt['phase_summary'] = collect_run(out, a.nodes, a.transactions)
    receipt['checks']['markers'] = dict(valid=receipt['phase_summary']['valid'])
    receipt['passed'] = receipt['passed'] and receipt['phase_summary']['valid']
if business_mode:
    memory_samples.append(memory_snapshot())
    if not oom_gate(memory_samples):pre_barrier_failures.append('oom_or_missing_cgroup_evidence')
    if not business_barrier_passed:pre_barrier_failures.append('barrier_incomplete_or_failed')
    if business_barrier_passed and len(barrier_released_nodes)!=a.nodes:pre_barrier_failures.append('barrier_release_incomplete')
    hard=('no_guest_error','no_fatal','exact_values','coordinator_exit','fsync','wal_nonempty','queue_empty')
    for n in range(a.nodes):
        for k in hard:
            if not checks[str(n)].get(k,False):pre_barrier_failures.append('%s_node%d'%(k,n))
    outstanding={p.name:json.loads(p.read_text()) for p in out.glob('*-live.json')}
    fault_records=[]
    fault_path=ROOT/'post-barrier-fault.jsonl'
    if os.environ.get('P6_TEST_POST_BARRIER_DROP') and fault_path.exists():
        fault_records=[json.loads(l) for l in fault_path.read_text().splitlines()]
    shutdown=business_barrier_passed and any(exits_before.get('gem5-%d'%n) is None for n in range(a.nodes))
    receipt.update(acceptance_scope='business_barrier',business_barrier_passed=business_barrier_passed,
        barrier_reached=len(barrier_nodes)==a.nodes,barrier_released=len(barrier_released_nodes)==a.nodes,barrier_nodes=barrier_nodes,barrier_released_nodes=barrier_released_nodes,
        post_barrier_node_shutdown=shutdown,post_barrier_outstanding=outstanding_records(outstanding)+fault_records,
        test_post_barrier_read_hit=bool(fault_records),
        post_barrier_live=outstanding,barrier_snapshots=arrival_snapshots,
        pre_barrier_failures=pre_barrier_failures,cleanup_round_limit=cleanup_rounds.limit,
        cleanup_rounds=cleanup_rounds.rounds,cleanup_stop_reason=cleanup_stop_reason or 'NATURAL_EXIT',
        cleanup_observations=cleanup_observations,
        cgroup_memory_samples=memory_samples,oom_gate_passed=oom_gate(memory_samples))
    receipt['passed']=business_barrier_passed and not pre_barrier_failures and not observation_errors
    receipt['status']='BUSINESS_BARRIER_PASS' if receipt['passed'] else 'FAIL'
    receipt['post_barrier_status']='POST_BARRIER_NODE_SHUTDOWN' if shutdown else 'NATURAL_EXIT'
(out/'result.json').write_text(json.dumps(receipt, indent=2)+'\n')
print(json.dumps(receipt, indent=2), '\nEvidence:', out, flush=True)
raise SystemExit(0 if receipt['passed'] else 1)
