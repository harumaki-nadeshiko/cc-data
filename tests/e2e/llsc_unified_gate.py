#!/usr/bin/env python3
"""Bounded targeted gate, never the full M1 matrix. Docker-only execution."""
import concurrent.futures
import hashlib
import json
import os
import pathlib
import subprocess
import time

ROOT=pathlib.Path(__file__).resolve().parents[2]
BASE=ROOT/'logs'/os.environ.get('LLSC_GATE_DIR','llsc_unified_gate')


def jobs():
    # 2 consecutive 1k rounds, representative 2n and 8n topologies, both Homes.
    for repeat in (1,2):
        for n,tc,arm in ((8,241,'optimized'),(8,242,'ha-vi'),
                         (2,241,'ha-vi'),(2,242,'optimized'),
                         (2,250,'optimized'),(8,251,'ha-vi'),(2,252,'optimized')):
            yield dict(nodes=n,tc=tc,arm=arm,rounds=1000,repeat=repeat,group='1k')
    for arm in ('optimized','ha-vi'):
        for tc in (249,253,246,2):
            yield dict(nodes=2,tc=tc,arm=arm,rounds=1000,repeat=1,group='regression')
    for arm in ('optimized','vanilla','ha-vi'):
        yield dict(nodes=8,tc=241,arm=arm,rounds=200,repeat=1,group='8n200')
    yield dict(nodes=8,tc=250,arm='optimized',rounds=200,repeat=1,group='8n200')


def run(spec):
    label='_'.join(str(spec[k]) for k in ('group','nodes','tc','arm','repeat'))
    runid=BASE.name+'_'+label
    logdir=BASE/runid
    env=dict(os.environ,GEM5_BIN=str(ROOT/'build/ARM/gem5.opt'),
        M1_PREBUILT_DIR=str(ROOT/'build/m1/workloads'),EP_SE_PRIMITIVES='0' if spec['tc']==2 else '1',
        M1_ENTRY='lse' if spec['tc']==246 else 'llsc',M1_ROUNDS=str(spec['rounds']),EP_SE_TEST_ROUNDS=str(spec['rounds']),
        M1_LLSC_MODE='token' if spec['tc'] in (241,242) else 'legacy',
        EP_HA_PROFILE='ha-vi' if spec['arm']=='ha-vi' else 'ubcc',
        UBCC_BATCH_RS='0' if spec['arm']=='vanilla' else '1',
        UBCC_POLICY='naive' if spec['arm']=='vanilla' else 'spill',EP_SILENT_UPGRADE='0',
        E2E_NO_LISTENERS='1',E2E_RUN_ID=runid,LOG_BASE=str(logdir),
        E2E_IPC_DIR='/dev/shm/llsc-'+hashlib.sha256(runid.encode()).hexdigest()[:16],TIMEOUT_SEC=str(
            max(180,int(2*(40+spec['rounds']*(.4 if spec['tc']==246 else .06)*(4 if spec['nodes']==8 else 1))+120))))
    start=time.monotonic()
    with (BASE/(label+'.runner.log')).open('w') as output:
        proc=subprocess.run(['bash','tests/e2e/run_multi.sh',f"--{spec['nodes']}n1s",str(spec['tc'])],
            cwd=ROOT,env=env,stdout=output,stderr=subprocess.STDOUT)
    watchdog=logdir/f"watchdog_tc{spec['tc']}.json"
    state=json.loads(watchdog.read_text()) if watchdog.exists() else {'status':'NOT_APPLICABLE' if spec['tc']==2 else 'MISSING'}
    result=dict(spec,status='PASS' if proc.returncode==0 else 'FAIL',exit_code=proc.returncode,
        seconds=round(time.monotonic()-start,2),log=str(logdir),watchdog=state.get('status'),business=state.get('business'))
    (BASE/(label+'.json')).write_text(json.dumps(result,indent=2))
    print(json.dumps(result),flush=True)
    return result


def main():
    if not pathlib.Path('/.dockerenv').exists():
        raise SystemExit('Docker ubcc-dev:ubuntu20.04 required')
    BASE.mkdir(exist_ok=True)
    results=[]
    # Freeze one hash before any run. Workload compilation is not part of runs.
    hashes=subprocess.check_output(['sha256sum','build/ARM/gem5.opt','build/bin/ubio','build/bin/networksim'],cwd=ROOT,text=True)
    (BASE/'SHA256SUMS').write_text(hashes)
    # Subsequent repeats are ordered per key by executing complete batches.
    specs=list(jobs())
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for phase in (0,1,2):
            pending=[s for s in specs if (s['repeat'] if s['group']=='1k' else 0)==phase]
            active={}
            while pending or active:
                used=sum(2*s['nodes']+1 for s in active.values())
                for spec in list(pending):
                    slots=2*spec['nodes']+1
                    if used+slots<=30:
                        active[pool.submit(run,spec)]=spec; used+=slots; pending.remove(spec)
                if not active:
                    raise SystemExit('CPU budget cannot serve pending job')
                done,_=concurrent.futures.wait(active,return_when=concurrent.futures.FIRST_COMPLETED)
                for future in done:
                    results.append(future.result()); del active[future]
                (BASE/'results.json').write_text(json.dumps(results,indent=2))
    after=subprocess.check_output(['sha256sum','build/ARM/gem5.opt','build/bin/ubio','build/bin/networksim'],cwd=ROOT,text=True)
    assert hashes==after,'binary changed inside test epoch'
    return int(any(r['status']!='PASS' for r in results))


if __name__=='__main__':
    raise SystemExit(main())
