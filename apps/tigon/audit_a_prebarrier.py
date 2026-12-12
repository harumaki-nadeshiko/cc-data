"""Read-only analysis of sealed run; never changes the original classification."""
from pathlib import Path
import json,hashlib,time
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
b=root/'build/tigon/business-barrier-sealed-20261124/a-barrier-ycsb-8n-on0'
r=json.loads((b/'result.json').read_text());rows=[]
for n in range(8):
 phases=[json.loads(l) for l in (b/f'node{n}/phase_stats.jsonl').read_text().splitlines()]
 tx=[x for x in phases if x['phase']=='txn'];last=tx[-1]
 pc=[json.loads(l) for l in (b/f'gem5-{n}-pc.jsonl').read_text().splitlines()]
 worker=[x for x in pc if str(x['cpu'])=='3'];end=worker[-1];start=next(x for x in worker if int(x['tick'])>=60000000000)
 rows.append(dict(node=n,commits=last['commits'],last_commit_tick=last['tick'],
  last_commit_wall=last['wall_seconds'],seconds_before_manual_stop=r['elapsed_seconds']-last['wall_seconds'],
  last_phase=phases[-1]['phase'],last_worker=end,worker_window=dict(start=start,
  inst_delta=int(end['insts'])-int(start['insts'])),last_five_commits=[{k:x[k] for k in ('commits','tick','wall_seconds')} for x in tx[-5:]],
  barrier_lines=[l for l in (b/f'node{n}/guest.log').read_text().splitlines() if 'BARRIER' in l]))
out=root/'build/tigon'/('a-prebarrier-audit-'+str(time.time_ns()));out.mkdir()
receipt=dict(run='sim-8n1s-1795603628181297676',elapsed=r['elapsed_seconds'],nodes=rows,
 bt_files={p.name:'ATTACH_DENIED' if 'Operation not permitted' in p.read_text() else 'REVIEW_REQUIRED' for p in b.glob('*.bt.txt')},
 conclusion='MANUAL_STOP_INCOMPLETE; continued commits observed; no sustained stall established',
 source_result_sha256=hashlib.sha256((b/'result.json').read_bytes()).hexdigest())
(out/'audit.json').write_text(json.dumps(receipt,indent=2));print(out)
for x in rows:print(x['node'],x['commits'],round(x['last_commit_wall'],3),round(x['seconds_before_manual_stop'],3),x['worker_window']['inst_delta'])
