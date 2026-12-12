"""Summarize marked node-wide intervals without mistaking them for one txn's cost."""
import json
from pathlib import Path


def collect_run(out, nodes, transactions):
    out = Path(out)
    summary = dict(valid=True, nodes={}, pc_classification='periodic samples; run classify_pc.py for occupancy labels',
                   address_classification='not available from frozen fast binary',
                   warmup='disabled (--time_to_warmup=0)',
                   roi='functional run window, not formal performance ROI',
                   ubio='whole-run emitted log counters only; no exact per-tx causal attribution',
                   interval_scope='all CPUs on a node; includes peers, helper threads, retries and marker overhead')
    for n in range(nodes):
        p = out/('node%d'%n)/'phase_stats.jsonl'
        rows = [json.loads(line) for line in p.read_text().splitlines()] if p.exists() else []
        phases = [r['phase'] for r in rows]
        txns = [r['commits'] for r in rows if r['phase']=='txn']
        required = ['sim_start','init_end','load_end','run_begin','run_end','exit','guest_exit','drain_begin','drain_end']
        valid = all(phases.count(k)==1 for k in required) and txns==list(range(1,transactions+1))
        positions = [phases.index(k) for k in required] if all(k in phases for k in required) else []
        valid = valid and positions==sorted(positions)
        valid = valid and all(b['tick']>=a['tick'] and b['committed_insts']>=a['committed_insts'] for a,b in zip(rows,rows[1:]))
        device = out/('gem5-%d-device.jsonl'%n)
        events = [json.loads(x) for x in device.read_text().splitlines()] if device.exists() else []
        ubio = {}
        for path in out.glob('ubio-%d*-event-buckets.json'%n):
            data=json.loads(path.read_text())
            for bucket,counts in data['buckets'].items():
                target=ubio.setdefault(int(bucket),{})
                for tag,value in counts.items(): target[tag]=target.get(tag,0)+value
        intervals=[]
        for a,b in zip(rows,rows[1:]):
            selected = [e for e in events if a['tick'] < int(e['complete']) <= b['tick']]
            intervals.append(dict(begin=a['phase'],end=b['phase'],commits=b['commits'],
                sim_ticks=b['tick']-a['tick'],wall_seconds=b['wall_seconds']-a['wall_seconds'],
                committed_insts=b['committed_insts']-a['committed_insts'],
                chi_queue_enqueues=b['chi_queue_enqueues']-a['chi_queue_enqueues'],
                syscall_calls=b['syscall_calls']-a['syscall_calls'],
                device_completions=len(selected),fsync=sum(e['op'] in ('fsync','fdatasync') for e in selected),
                write_bytes=sum(int(e['result']) for e in selected if e['op'] in ('write','writev','pwrite64') and int(e['result'])>0)))
            intervals[-1]['ubio_emitted_records_in_whole_buckets'] = sum(sum(c.values()) for k,c in ubio.items()
                if a['tick'] <= k*100000000 and (k+1)*100000000 <= b['tick'])
            intervals[-1]['ubio_boundary_uncertainty_ticks'] = 100000000
        summary['nodes'][str(n)] = dict(valid=valid,markers=rows,intervals=intervals,
            device_completions=len(events),insts=rows[-1]['committed_insts'] if rows else None,
            sim_ticks=rows[-1]['tick'] if rows else None)
        summary['valid'] = summary['valid'] and valid
    (out/'phase_summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    return dict(valid=summary['valid'],file=str(out/'phase_summary.json'))
