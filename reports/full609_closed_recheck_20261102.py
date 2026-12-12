"""Independent strict replay of intact evidence, never rewrite raw receipts."""
import concurrent.futures
import json
import os
from pathlib import Path
import subprocess
import sys
import time

sys.path.insert(0, '/work/scripts')
import phase1_artifacts as frozen

ROOT = Path('/work/logs/full609-streaming-20261102')
OUT = ROOT/'closed-recheck'
OUT.mkdir(exist_ok=True)


def check(row):
    started = time.time()
    out = OUT/row['run_id']
    out.mkdir(exist_ok=False)
    command = row['streaming_command']
    paths = []
    for i,arg in enumerate(command):
        if arg != '--file':
            continue
        path = Path(command[i+1])
        if not path.exists() and path.with_name(path.name+'.zst').exists():
            path = path.with_name(path.name+'.zst')
        assert path.exists(), path
        paths.append(path)
    simouts = [p for p in paths if p.name.startswith('simout_n')]
    others = [p for p in paths if p not in simouts]
    env = dict(os.environ, EP_CHECKER_SCRATCH_ROOT=str(out), SQLITE_TMPDIR=str(out),
        TMPDIR=str(out), EP_CHECKER_STATS=str(out/'checker-stats.json'),
        EP_CHECKER_PROGRESS=str(out/'checker-progress.json'))
    cmd = ['python3','/work/tests/e2e/verify.py','--tc',str(row['tc']),
        '--stream-output',str(out/'streaming'),'--max-rss-mib','768',
        '--simout'] + list(map(str,simouts)) + ['--fault-log'] + list(map(str,others))
    before = frozen.sha256(Path(row['log_base'])/'verdict.json')
    frozen.write_json(out/'command.json',cmd)
    with (out/'verify.log').open('w') as f:
        code = subprocess.run(cmd,env=env,stdout=f,stderr=subprocess.STDOUT).returncode
    stats = json.loads((out/'streaming/stats.json').read_text()) if (out/'streaming/stats.json').exists() else {}
    verdict = (out/'verify.log').read_text()
    valid = (code==0 and stats.get('verdict')=='PASS' and stats.get('archives_verified') is True
        and '>>> TC%d PASSED <<<' % row['tc'] in verdict
        and row.get('evidence_close',{}).get('gzip_footers_verified')
        and row.get('evidence_close',{}).get('zstd_roundtrips_verified')
        and row.get('child_exit_codes') and all(v==0 for v in row['child_exit_codes'].values())
        and row.get('watchdog_status') in ('PASS','PASS_WATCHDOG'))
    result = dict(item_id=row['item_id'],run_id=row['run_id'],status='PASS' if valid else 'ERROR',
        reason='same complete evidence; strict default streaming replay PASS' if valid else verdict,
        raw_status=row['status'],exit_code=code,checker_stats=stats,
        source_verdict=str(Path(row['log_base'])/'verdict.json'), source_verdict_sha256=before,
        raw_receipt_unchanged=frozen.sha256(Path(row['log_base'])/'verdict.json')==before,
        started=started,elapsed_sec=time.time()-started,verifier_output=verdict,
        receipt=str(out/'result.json'))
    frozen.write_json(out/'result.json',result)
    print(result['status'],row['item_id'],round(result['elapsed_sec'],3),flush=True)
    return result


rows = json.loads((ROOT/'results.json').read_text())
selected = [r for r in rows if r['status']=='ERROR' and r.get('streaming_command') and
            r.get('evidence_close',{}).get('gzip_footers_verified')]
frozen.write_json(OUT/'scope.json',dict(items=[r['item_id'] for r in selected],jobs=96,
    semantics='independent checker replay only; raw pipeline results immutable'))
results=[]
with concurrent.futures.ThreadPoolExecutor(max_workers=96) as pool:
    futures=[pool.submit(check,r) for r in selected]
    for future in concurrent.futures.as_completed(futures):
        results.append(future.result())
        frozen.write_json(OUT/'results.json',results)
