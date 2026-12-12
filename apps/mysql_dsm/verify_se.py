#!/usr/bin/env python3
"""Re-run the independent P5 oracle using SQL captured by the SE guest."""
import json
from pathlib import Path
import sys
from verify import verify

assert Path('/.dockerenv').exists(), 'Docker-only'
out = Path(sys.argv[1])
result = json.loads((out / 'result.json').read_text())
queries = {'SELECT id,balance,version FROM p5.accounts ORDER BY id': 'accounts',
           'SELECT xid,data_sql FROM p5.receipts': 'receipts',
           'SELECT xid FROM p5.aborts': 'aborts', 'XA RECOVER': 'xa-final'}
def sql(n, q):
    return [line.split('\t') for line in (out / f'n{n}' / (queries[q] + '.tsv')).read_text().splitlines()]
answer = verify(out, result['nodes'], result['epoch'], 5, sql)
for n in range(result['nodes']):
    assert (out / f'n{n}/xa-before-restart.tsv').read_text() == (out / f'n{n}/xa-after-restart.tsv').read_text()
print(json.dumps(answer, indent=2))
