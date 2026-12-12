#!/usr/bin/env python3
"""Manifest-first conservative archival of explicitly superseded campaigns."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import time
from archive_run_logs import archive_file, protected, archive_run
import phase1_artifacts as frozen

CANDIDATES = {
    'upgrade-orphan-fix-20261030T1202Z': 'invalidated; replaced by closed-checker and remaining-design',
    'patch-combo-20261029': 'superseded protocol/checker campaign; keep final receipts',
    'se-phase1': 'old M1/M2/558 superseded by closed-checker full609',
    'b-fix-m1m2-r2-20260927': 'superseded build/log snapshot; retain all metric results',
    'v6-m3-20261014': 'old source/log snapshot; retain M3 results and later 3arm/4arm classes',
    'results': 'old September diagnostic logs; retain structured metric results',
    'tc254264-single-o3-20261029': 'superseded by current smoke/full609',
    'pristine-o3-ubcc-20261029': 'superseded by current smoke/full609',
}
KEEP = ('closed-checker-20261101', 'remaining-design-smoke-20261101',
        'tc260-test-only-final-20261031', 'evidence-adaptive-20261031')


def plan(base, output):
    output.mkdir(parents=True, exist_ok=False)
    rows, keep = [], []
    for root in sorted(base.iterdir()):
        if root.name not in CANDIDATES:
            keep.append(dict(path=str(root), action='KEEP', reason='latest/protected or not confirmed superseded'))
            continue
        for path in root.rglob('*'):
            if not path.is_file() or path.is_symlink(): continue
            if protected(path) or path.suffix in ('.json', '.tsv', '.csv', '.md'):
                continue
            if path.suffix in ('.log', '.txt') or path.name.startswith('simout_n'):
                stat = path.stat()
                rows.append(dict(path=str(path), action='LOSSLESS_ZSTD_THEN_UNLINK',
                    reason=CANDIDATES[root.name], bytes=stat.st_size,
                    allocated_bytes=stat.st_blocks*512, mtime_ns=stat.st_mtime_ns))
    frozen.write_json(output/'manifest.json', dict(created=time.time(), keep=keep,
        required_keep=list(KEEP), candidates=CANDIDATES,
        policy='preserve every reports/summary/verdict/results; archive only raw logs; no whole-directory deletion',
        file_count=len(rows), raw_bytes=sum(r['bytes'] for r in rows), files=rows))
    with (output/'manifest.tsv').open('w') as stream:
        stream.write('action\tbytes\tpath\treason\n')
        for row in keep+rows:
            stream.write('%s\t%s\t%s\t%s\n' % (row['action'],row.get('bytes',0),row['path'],row['reason']))
    print(json.dumps(dict(manifest=str(output/'manifest.json'),files=len(rows),
        raw_bytes=sum(r['bytes'] for r in rows))),flush=True)


def apply(base, output, jobs):
    data=json.loads((output/'manifest.json').read_text())
    before=os.statvfs(base)
    def one(row):
        path=Path(row['path'])
        if not path.exists() and path.with_name(path.name+'.zst.archive.json').exists():
            receipt=json.loads(path.with_name(path.name+'.zst.archive.json').read_text())
            receipt['allocated_freed_bytes']=row['allocated_bytes']-Path(receipt['archive_path']).stat().st_blocks*512
            return receipt
        if path.stat().st_mtime_ns != row['mtime_ns'] or path.stat().st_size != row['bytes']:
            raise RuntimeError('changed since plan: '+str(path))
        receipt=archive_file(path)
        receipt['allocated_freed_bytes']=row['allocated_bytes']-Path(receipt['archive_path']).stat().st_blocks*512
        return receipt
    totals=Counter()
    with (output/'receipts.jsonl').open('a') as stream, ThreadPoolExecutor(max_workers=jobs) as pool:
        for receipt in pool.map(one,data['files']):
            stream.write(json.dumps(receipt)+'\n');stream.flush()
            for key in ('raw_bytes','archive_bytes','allocated_freed_bytes'):totals[key]+=receipt[key]
            totals['files']+=1
            if totals['files']%100==0:
                frozen.write_json(output/'summary.json',dict(totals,status='RUNNING'))
    after=os.statvfs(base)
    frozen.write_json(output/'summary.json',dict(totals,status='PASS',
        filesystem_free_delta=(after.f_bavail-before.f_bavail)*after.f_frsize,
        required_keep_verified=all((base/n).exists() for n in KEEP)))


def prune_prior(repo, output):
    """Keep aggregates/results untouched; only prune actually verified PASS runs."""
    receipts=[]
    for path in sorted((repo/'logs').glob('*/runs/*/result.json')):
        row=json.loads(path.read_text())
        if row.get('status')!='PASS': continue
        if not (row.get('verified') and row.get('verify_executed') and row.get('exit_code')==0):continue
        for key in ('log_base','guest_output'):
            if str(row[key]).startswith('/work/'):row[key]=str(repo/str(row[key])[6:])
        archive_run(row)
        receipts.append({k:row.get(k) for k in ('item_id','retention_policy','output_bytes_before_archive','output_bytes_after_archive')})
    frozen.write_json(output/'prior-pass-retention.json',receipts)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode',choices=('plan','apply','prune-prior'))
    p.add_argument('--base',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    p.add_argument('--jobs',type=int,default=32)
    a=p.parse_args()
    if not Path('/.dockerenv').exists():p.error('Docker required')
    if a.mode=='plan':plan(a.base,a.output)
    elif a.mode=='apply':apply(a.base,a.output,a.jobs)
    else:prune_prior(a.base,a.output)
