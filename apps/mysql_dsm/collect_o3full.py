#!/usr/bin/env python3
"""Small O3 paired receipts, original full trace hashes and explicit exit caveat."""
import gzip
import hashlib
import json
from pathlib import Path
import re
import shutil

assert Path('/.dockerenv').exists(), 'Docker-only'
root=Path(__file__).resolve().parents[2]
build=root/'build/mysql_dsm'
dest=root/'apps/mysql_dsm/evidence/o3full1'
dest.mkdir(parents=True,exist_ok=True)
def sha(p):
    h=hashlib.sha256()
    with p.open('rb') as f:
        for block in iter(lambda:f.read(1<<20),b''):h.update(block)
    return h.hexdigest()
summary={}
for name in ('o3full1','o3full1r','o3full1r.preflight-failed'):
    source=build/name;target=dest/name;target.mkdir(exist_ok=True)
    result=json.loads((source/'result.json').read_text())
    entry=dict(result=result,full_traces={},nodes={})
    for pattern in ('*.json','*.jsonl','node*/p5.log','node*/p5.err','node*/architecture.json',
                    'run*/*.tsv','run*/decision*.log','run*/n*/*.tsv','run*/n*/server*.err',
                    'oracle/*.json'):
        for path in source.glob(pattern):
            to=target/path.relative_to(source);to.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(path,to)
    for n in range(2):
        path=source/f'gem5{n}.log.gz'
        if not path.exists():continue
        info=dict(sampled_peak_live=0,thread_samples=0,expanded_access_records=0,unexpected_denials=[])
        live=0
        with gzip.open(path,'rt',errors='replace') as f:
            for number,line in enumerate(f,1):
                if '[P3-THREAD-SAMPLE]' in line:
                    info['sampled_peak_live']=max(info['sampled_peak_live'],live)
                    info['thread_samples']+=1;live=0
                if '[P3-THREAD]' in line and re.search(r'\bstatus=[01]\b',line):live+=1
                info['expanded_access_records']+='accesses=' in line
                if ('P3-MANIFEST-DENY' in line or 'P3-ENOSYS' in line) and 'unknown syscall=439' not in line:
                    info['unexpected_denials'].append(dict(line=number,text=line.strip()))
        info['sampled_peak_live']=max(info['sampled_peak_live'],live)
        entry['nodes'][str(n)]=info
        assert not info['unexpected_denials']
    for path in source.glob('*.log.gz'):
        entry['full_traces'][str(path.relative_to(root))]=dict(bytes=path.stat().st_size,sha256=sha(path))
    if (source/'terminal-audit.json').exists():
        audit=json.loads((source/'terminal-audit.json').read_text())
        for n,item in audit['nodes'].items():
            entry['nodes'][n].update(device=item['device'],fsync=item['fsync'],panic=item['panic'],
                ready=item['server_ready'],shutdown=item['server_shutdown'],
                terminal=item['terminals'],protocol=item['ubio_states'])
    summary[name]=entry
recover=json.loads((build/'o3full1r/result.json').read_text())
assert recover['mysql_architecture_passed'] and recover['verification']['passed']
manifest=dict(scope='O3 CHI/EP/UBIO SQL/XA paired recovery PASS with audited prior; prepare raw host-exit FAIL retained',
    clean_prepare_host_exit=False,recover_clean_host_exit=True,
    strict_two_stage_original_runner_pass=False,
    sql_xa_functional_oracle_pass=True,runs=summary,
    sources={str(p.relative_to(root)):sha(p) for p in (root/'apps/mysql_dsm').iterdir() if p.is_file()})
(dest/'campaign.json').write_text(json.dumps(manifest,indent=2)+'\n')
hashes={str(path.relative_to(dest)):sha(path) for path in dest.rglob('*')
        if path.is_file() and path.name!='manifest.json'}
(dest/'manifest.json').write_text(json.dumps(hashes,indent=2)+'\n')
print(json.dumps({name:dict(passed=v['result']['passed'],nodes=v['nodes']) for name,v in summary.items()},indent=2))
