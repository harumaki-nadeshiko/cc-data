"""Render current receipt audit, keeping active and failed cells explicit."""
import argparse
import json
from pathlib import Path
import time

p=argparse.ArgumentParser();p.add_argument('root',type=Path);a=p.parse_args()
d=json.loads((a.root/'matrix-summary.json').read_text());runs={r['run']:r for r in d['runs']}
lines=['# Candidate09 业务矩阵收据','',time.strftime('%Y-%m-%d %H:%M:%S UTC',time.gmtime(d['timestamp'])),
       '', '|格|状态|wall(s)|sim(s)|commits|ring/WAL/drain|证据|','|---|---|---:|---:|---|---|---|']
for c in d['cells']:
    r=runs.get(c['run']);nodes=r['node_metrics'] if r else {}
    commits='/'.join(str(nodes[n]['commits']) for n in sorted(nodes,key=int)) if nodes else '—'
    def ring_ok(x):return x['ring'] and x['ring'][0]==x['ring'][1] and x['ring'][2:]==[0,0]
    def all_status(fn):return 'yes' if nodes and all(fn(x) for x in nodes.values()) else 'no/未取得'
    checks='ring %s; WAL %s; drain %s'%(all_status(ring_ok),all_status(lambda x:x['wal_bytes']>0),all_status(lambda x:x['drain'] and x['drain'].get('global_drained')))
    lines.append('|%s|%s|%s|%s|%s|%s|`%s`|'%(c['label'],c['status'],round(r['wall'],1) if r else '—',round(r['sim_seconds'],9) if r else '—',commits,checks,c['run'] or '—'))
for c in d['cells']:
    if not c['run']:continue
    r=runs[c['run']]
    lines+=['','## '+c['label'],'','- 责任/进展分类：`'+r['progress_class']+'`。',
            '- 失败检查：`'+json.dumps(r['failures'],ensure_ascii=False)+'`。',
            '- RU-RECOVERY 分阶段计数：`'+json.dumps(r['recovery'],ensure_ascii=False)+'`。',
            '- 计数口径：`'+json.dumps(r['recovery_scope'],ensure_ascii=False)+'`。',
            '- 全流 UBIO tag 计数（若已结束）：`'+json.dumps(r['stream_tag_totals'],ensure_ascii=False)+'`。',
            '- SHA：`'+json.dumps({k:v for k,v in r['sha256'].items() if k.endswith(('gem5.fast','/ubio','bench_ycsb.elf'))})+'`。']
lines+=['','## 编排审计','',
        '- 旧 WAIT_STAGE1 是跨候选依赖 `final08-on0/.../result.json` 未生成，并非挂载错误。',
        '- 新 matrix09 独立执行缺失格；不终止现有旧编排或仿真。',
        '- 旧日志16MiB截断，不能将末条UBCC周期状态当当前状态；新runner有独立实时状态JSON。',
        '- 所有ACTIVE格尚无终态result.json，不能凭tick/PC增长判PASS。']
(a.root/'matrix-results.md').write_text('\n'.join(lines)+'\n')
print('\n'.join(lines[:17]))
