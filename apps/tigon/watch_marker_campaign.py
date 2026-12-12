"""Docker-only read-only watcher; keeps reports current after launch returns."""
import argparse
import json
from pathlib import Path
import time

from marker_report import audit, markdown

assert Path('/.dockerenv').exists(), 'Docker required'
p=argparse.ArgumentParser();p.add_argument('base',type=Path);p.add_argument('--interval',type=int,default=300)
a=p.parse_args()
while True:
    template=(a.base/'report-template.md').read_text()
    data=audit(a.base,inspect_docker=False)
    (a.base/'campaign_summary.json').write_text(json.dumps(data,indent=2)+'\n')
    table=markdown(data)
    (a.base/'campaign_results.md').write_text(table)
    report=template+'\n\n## 自动更新结果快照\n\n'+table
    (a.base/'reports').mkdir(exist_ok=True)
    (a.base/'reports/phase6_phase_instruction_20261113.md').write_text(report)
    complete=len(data['jobs'])==6 and all(j['status'] in ('PASS','NONPASS','TIMEOUT') for j in data['jobs'])
    if complete:
        (a.base/'all-complete.json').write_text(json.dumps(dict(ended_epoch=time.time(),
            statuses={j['label']:j['status'] for j in data['jobs']},
            extrapolation='short samples do not establish 1M correctness or stable marginal cost'),indent=2)+'\n')
        break
    time.sleep(a.interval)
