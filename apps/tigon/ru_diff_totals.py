"""Generate immutable task-baseline diffstat and a human-readable table."""
import argparse
import json
from pathlib import Path
import subprocess

ROOT=Path(__file__).resolve().parents[2]
base=ROOT/'build/tigon/existing-sharer-ru-20261113'
p=argparse.ArgumentParser();p.add_argument('--snapshot',default='delivery');a=p.parse_args()
dest=base/a.snapshot
manifest=json.loads((dest/'manifest.json').read_text())
rows=[]
created={'protocol/RURecovery.hh','tools/ru_recovery_test.cc','apps/tigon/ru_line.cc',
         'apps/tigon/ru_stage_snapshot.py','apps/tigon/build_ru_candidate.py',
         'apps/tigon/ru_inspect.py','apps/tigon/ru_campaign.py','apps/tigon/ru_fault_matrix.py',
         'apps/tigon/ru_matrix_watch.py','apps/tigon/ru_stage_status.py',
         'apps/tigon/ru_gated_campaign.py','apps/tigon/ru_diff_totals.py'}
for name in manifest:
    old=base/'baseline'/name;new=dest/name
    if name in created: old=Path('/dev/null')
    d=subprocess.run(['git','diff','--no-index','--numstat',str(old),str(new)],text=True,capture_output=True)
    if d.returncode not in (0,1): raise RuntimeError(d.stderr)
    if d.stdout:
        add,delete,_=d.stdout.split('\t',2);rows.append(dict(file=name,added=int(add),deleted=int(delete)))
total=dict(files=rows,added=sum(r['added'] for r in rows),deleted=sum(r['deleted'] for r in rows))
(base/'delivery-diffstat.json').write_text(json.dumps(total,indent=2)+'\n')
table=['|文件（相对本任务开始时dirty快照）|新增|删除|','|---|---:|---:|']
table += ['|`%s`|%d|%d|'%(r['file'],r['added'],r['deleted']) for r in rows]
table += ['|**总计**|**%d**|**%d**|'%(total['added'],total['deleted'])]
(base/'delivery-diffstat.md').write_text('\n'.join(table)+'\n')
print('\n'.join(table))
