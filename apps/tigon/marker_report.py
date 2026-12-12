"""Read-only live campaign audit; never launch, stop, or relabel a simulation."""
import argparse
import json
from pathlib import Path
import re
import subprocess
import time


def read_json(path, default=None):
    return json.loads(path.read_text()) if path.exists() else default


def audit(base, inspect_docker=True):
    result=dict(generated_epoch=time.time(), jobs=[])
    for job in sorted((base/'jobs').iterdir()):
        label=job.name
        launch=read_json(job/'campaign'/label/'launch.json',{})
        completion=read_json(job/'campaign'/label/'completion.json',{})
        runs=sorted((job/'build/tigon').glob('sim-*'))
        row=dict(label=label,container='p6-markers-'+label,
                 workspace=str(job),launch=launch,completion=completion)
        command=launch.get('command',[])
        for option,name in [('--nodes','node_count'),('--sockets','sockets'),('--transactions','transactions')]:
            row[name]=int(command[command.index(option)+1]) if option in command else None
        if not runs:
            row['status']='NO_RUN';result['jobs'].append(row);continue
        run=runs[0];row['run']=str(run)
        receipt=read_json(run/'result.json')
        row['status']=('PASS' if receipt['passed'] else 'NONPASS') if receipt else 'RUNNING'
        if receipt:
            row.update(passed=receipt['passed'],wall_seconds=receipt['elapsed_seconds'],
                       observation_errors=receipt['observation_errors'],
                       failed_checks={n:[k for k,v in c.items() if not v] for n,c in receipt['checks'].items()})
            if not receipt['passed'] and receipt['elapsed_seconds']>=43200 and any(
                    v is None for k,v in receipt['exits_before_cleanup'].items() if k.startswith('gem5-')):
                row['status']='TIMEOUT'
        else:
            row['wall_seconds']=time.time()-launch.get('started_epoch',time.time())
        row['processes']=[]
        if (run/'launches.jsonl').exists():
            row['processes']=[json.loads(x) for x in (run/'launches.jsonl').read_text().splitlines()]
        row['nodes']={}
        for node in sorted(run.glob('node[0-9]*')):
            stats=node/'phase_stats.jsonl'
            snapshots=[]
            if stats.exists():
                for line in stats.read_text().splitlines():
                    try: snapshots.append(json.loads(line))
                    except json.JSONDecodeError: pass  # concurrent final write
            txns=[r['commits'] for r in snapshots if r['phase']=='txn']
            info=dict(last_phase=snapshots[-1]['phase'] if snapshots else None,
                      last_committed_marker=max(txns,default=0),
                      marker_count=len(snapshots),
                      marker_order_prefix=[r['phase'] for r in snapshots[:4]],
                      sim_ticks=snapshots[-1]['tick'] if snapshots else None,
                      committed_insts=snapshots[-1]['committed_insts'] if snapshots else None,
                      phase_intervals={},per_tx=[])
            info['txn_sequence_valid_so_far']=txns==list(range(1,len(txns)+1))
            info['counters_monotonic_so_far']=all(b['tick']>=a['tick'] and
                b['committed_insts']>=a['committed_insts'] for a,b in zip(snapshots,snapshots[1:]))
            by_phase={r['phase']:r for r in snapshots if r['phase']!='txn'}
            for name,a,b in [('init','sim_start','init_end'),('load','init_end','load_end'),
                              ('worker_start','load_end','run_begin'),('run','run_begin','run_end'),
                              ('cleanup','run_end','exit'),('process_exit','exit','guest_exit'),
                              ('drain','drain_begin','drain_end')]:
                if a in by_phase and b in by_phase:
                    x,y=by_phase[a],by_phase[b]
                    info['phase_intervals'][name]={k:y[k]-x[k] for k in
                        ('tick','wall_seconds','committed_insts','chi_queue_enqueues','syscall_calls')}
            prev=by_phase.get('run_begin')
            for snap in (r for r in snapshots if r['phase']=='txn'):
                if prev:
                    info['per_tx'].append(dict(committed=snap['commits'],**{
                        k:snap[k]-prev[k] for k in ('tick','wall_seconds','committed_insts','chi_queue_enqueues','syscall_calls')}))
                prev=snap
            wal=run/('wal'+node.name[4:]+'_group_commit.txt')
            info['wal_bytes']=wal.stat().st_size if wal.exists() else 0
            row['nodes'][node.name]=info
        row['sim_ticks']=max((n['sim_ticks'] or 0 for n in row['nodes'].values()),default=0)
        row['committed_insts']=sum(n['committed_insts'] or 0 for n in row['nodes'].values())
        row['commits_observed']=sum(n['last_committed_marker'] for n in row['nodes'].values())
        if row['commits_observed']:
            row['all_phase_amortized_insts_per_observed_commit']=row['committed_insts']/row['commits_observed']
        steady=[]
        for n in row['nodes'].values(): steady.extend(n['per_tx'][1:])
        if steady:
            row['steady_intervals_excluding_first']={
                'count':len(steady),
                'mean_committed_insts':sum(v['committed_insts'] for v in steady)/len(steady),
                'mean_sim_ticks':sum(v['tick'] for v in steady)/len(steady),
                'mean_node_wall_seconds':sum(v['wall_seconds'] for v in steady)/len(steady)}
        row['marker_prefix_valid']=all(n['marker_order_prefix']==['sim_start','init_end','load_end','run_begin']
                                       for n in row['nodes'].values())
        row['marker_integrity_valid_so_far']=row['marker_prefix_valid'] and all(
            n['txn_sequence_valid_so_far'] and n['counters_monotonic_so_far'] for n in row['nodes'].values())
        row['pc_classification']=read_json(run/'pc_classification.json',{})
        # These are state evidence, not protocol progress counters.
        row['ubcc_last']={}
        for path in run.glob('ubio-*.log'):
            if not re.fullmatch(r'ubio-\d+(?:-\d+)?\.log',path.name): continue
            last=None
            with path.open(errors='replace') as stream:
                for line in stream:
                    if '[UBCC-STATE]' in line: last=line.strip()
            row['ubcc_last'][path.name]=last
        if inspect_docker:
            state=subprocess.run(['docker','inspect','-f','{{.State.Status}} {{.State.Pid}} {{.State.ExitCode}}',
                                  row['container']],text=True,capture_output=True)
            row['container_state']=state.stdout.strip()
        result['jobs'].append(row)
    return result


def markdown(data):
    text=['# P6 marker campaign live result table','',
          'RUNNING/partial 指标仅到最近 marker，不是全程 totals；未完成 run 不判 PASS。',
          'sim 是各节点最近 marker tick 的最大值；inst 是各节点最近 marker 全 CPU 提交指令之和。','',
          '|topology|tx/node|status|wall s|sim ticks (partial if running)|inst (partial if running)|observed commits|exit/drain|',
          '|---|---:|---|---:|---:|---:|---:|---|']
    for r in data['jobs']:
        text.append('|%sn%ss|%s|%s|%.1f|%s|%s|%s|%s|'%(r.get('node_count'),r.get('sockets'),
            r.get('transactions'),r['status'],r.get('wall_seconds',0),r.get('sim_ticks'),r.get('committed_insts'),
            r.get('commits_observed'), 'complete' if r['status']=='PASS' else 'not PASS'))
    for r in data['jobs']:
        text.extend(['','## '+r['label'],'','Container: `'+r['container']+'`; workspace: `'+r['workspace']+'`.',
                     'Runner/controller PID (container namespace): `%s/%s`.'%(r['launch'].get('runner_pid'),r['launch'].get('controller_pid')),
                     'State: `'+r.get('container_state','')+'`; marker prefix valid: `'+str(r.get('marker_prefix_valid'))+'`.','',
                     '|node|phase|sim ticks|wall s|inst|CHI queue enqueues|syscalls|','|---|---|---:|---:|---:|---:|---:|'])
        for node,n in r.get('nodes',{}).items():
            for name,v in n['phase_intervals'].items():
                text.append('|%s|%s|%s|%.3f|%s|%s|%s|'%(node,name,v['tick'],v['wall_seconds'],
                    v['committed_insts'],v['chi_queue_enqueues'],v['syscall_calls']))
        text.extend(['','Per-tx node-wide increments are in `campaign_summary.json` and each run `phase_summary.json`.',
                     'They include helper work/retries, not exclusive single-transaction attribution.'])
    ready={r['transactions']:r for r in data['jobs'] if r.get('node_count')==2 and
           r.get('sockets')==1 and r['status']=='PASS'}
    text.extend(['','## 1M extrapolation status',''])
    if all(k in ready for k in (32,64,128)):
        text.append('2n1s 32/64/128 已有完整 PASS；以下仅为短区间边际成本，不能证明 1M 线性成立。')
        for a,b in ((32,64),(64,128)):
            inst=(ready[b]['committed_insts']-ready[a]['committed_insts'])/(2*(b-a))
            wall=(ready[b]['wall_seconds']-ready[a]['wall_seconds'])/(2*(b-a))
            text.append('- %d→%d: aggregate marginal inst/commit=%.3f, observed campaign wall/commit=%.6f s.'%(a,b,inst,wall))
        text.append('wall 含并行争用与采集开销；跨拓扑、超出128tx的稳定性、长时回收/故障恢复仍未验证。')
    else:
        text.append('32/64/128 2n1s 尚未全部完整 PASS；不建立 1M 线性外推，不给伪造百分比。')
    return '\n'.join(text)+'\n'


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('base',type=Path)
    p.add_argument('--no-docker-inspect',action='store_true');a=p.parse_args()
    data=audit(a.base,not a.no_docker_inspect)
    (a.base/'campaign_summary.json').write_text(json.dumps(data,indent=2)+'\n')
    (a.base/'campaign_results.md').write_text(markdown(data))
    for row in data['jobs']:
        progress=','.join('%s:%s'%(k,v['last_committed_marker']) for k,v in row.get('nodes',{}).items())
        print(row['label'],row['status'],'wall=%.1f'%row.get('wall_seconds',0),progress,
              row.get('container_state',''))
