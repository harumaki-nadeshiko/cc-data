#!/usr/bin/env python3
"""Post-run evidence/paired verdicts; does not alter executable run receipts."""
import argparse
from collections import Counter, defaultdict
import concurrent.futures
import csv
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys
import time
import functools
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests/e2e'))
from fence_evidence import Snapshots
from bounded_logs import lines
from order_evidence import Decoder, expanded_lines

EVIDENCE=re.compile(r'\[(?:ORDER-[A-Z0-9_-]+|OUTER-[A-Z0-9_-]+|FENCE_RETURN|LITMUS-[A-Z0-9_-]+|LITMUS_ITERATION_DONE|MONITOR-LIFECYCLE|LLSC-(?:CAUSE|CANCEL|SUMMARY|ELF|LAUNCH|MODE)|(?:UBCC|HOME|CPU|EP|NODE)-STATE|PROCESS-MANIFEST-(?:INSTANTIATED|FINAL)|ORDER_ROUND_DONE|E2E_META|E2E-CPU-SWITCH|PHASE|M1-OP|SE-(?:ROUND|RESULT))\]')

def fields(text): return dict(re.findall(r'([A-Za-z_][A-Za-z_0-9]*)=([^\s]+)',text))
def digest(path): return hashlib.sha256(path.read_bytes()).hexdigest()
def write(path,data):
    temp=path.with_suffix(path.suffix+'.tmp')
    temp.write_text(json.dumps(data,indent=2,sort_keys=True)+'\n'); temp.replace(path)

def audit(row, roots):
    log=Path(row['log_base']); guest=Path(row['guest_output'])
    result=dict(item_id=row['item_id'], combo=row['combo'], repetition=row['repetition'],
        seed=row['seed'],tc=row['tc'],topo=row['topo'],arm=row['arm'],
        actual_contract=row['actual_contract'],historical_entry=row['historical_entry'],
        cpu_model=row['cpu_model'],rounds=row['rounds'],variant=row.get('variant'),
        monitor=row.get('monitor'),status=row['status'],first_failure=row.get('first_failure'),
        checker_sha256={name:digest(roots/row['combo']/'tests/e2e'/name) for name in
            ('memory_order_verify.py','protocol_watchdog.py','se_primitives_verify.py')},
        identity=row['identity'],errors=[],guest=[],llsc=[],endpoint_states=[],
        fence_snapshots=0,aligned_snapshots=0,locations=[])
    watchdog=log/f'watchdog_tc{row["tc"]}.json'
    if watchdog.exists():
        wd=json.loads(watchdog.read_text())
        result.update(watchdog=wd['status'],pending=len(wd.get('pending',[])),
            stable_eof_files=len(wd.get('stable_eof',{})),
            missing_endpoints=wd.get('missing_endpoints'),endpoint_states=wd.get('endpoint_states'))
        if not wd['status'].startswith('PASS'): result['errors'].append(dict(kind='watchdog',message=wd['status'],file=str(watchdog)))
    paths=sorted(log.glob('*/*.log'))+sorted(log.glob('*/*.oev.gz'))+sorted(log.glob('*.oev.gz'))+sorted(guest.glob('node*/simout_n*'))
    evidence=[]
    snapshots=Snapshots()
    tags=('ORDER-MONITOR','ORDER-MONITOR-B','ORDER-COLD','ORDER-RESULT','LLSC-CAUSE',
          'LLSC-CANCEL','LLSC-SUMMARY','LLSC-ELF','LLSC-LAUNCH','LLSC-MODE',
          'UBCC-STATE','CPU-STATE','EP-STATE','NODE-STATE','ORDER-FENCE','ORDER-ACCESS',
          'ORDER-OBLIGATION','ORDER-SCOPE','ORDER-CONFIG','ORDER-CPU-PRECHECK',
          'PROCESS-MANIFEST-INSTANTIATED','PROCESS-MANIFEST-FINAL','ORDER-CONTROL','E2E-CPU-SWITCH',
          'ORDER_ROUND_DONE','E2E_META','ORDER-PHASE','ORDER-LAUNCH','ORDER-MANIFEST',
          'ORDER-META','ORDER-ROLE','PHASE','M1-OP','SE-ROUND','SE-RESULT')
    decoder=Decoder()
    for path in paths:
        if path.exists():
            for number,line in enumerate(lines(path),1):
                if not EVIDENCE.search(line): continue
                e=decoder.expand(line,fields(line))
                evidence.append(line.rstrip())
                location=dict(file=str(path),line=number,raw=line.rstrip())
                if any('['+tag+']' in line for tag in ('ORDER-MONITOR','ORDER-MONITOR-B','ORDER-COLD','ORDER-RESULT','SE-RESULT')):
                    result['guest'].append(dict(e,location=location))
                    if e.get('errors','0')!='0': result['errors'].append(dict(kind='guest',message='errors='+e['errors'],**location))
                if '[LLSC-CAUSE]' in line and e.get('event') in ('ll_return','sc_return','sc_local_reject'):
                    result['llsc'].append(dict(e,location=location))
                if '[ORDER-FENCE]' in line and 'fenceId' in e:
                    try:
                        assembled=snapshots.consume(e)
                    except (KeyError, ValueError) as error:
                        result['errors'].append(dict(kind='snapshot-chunks',message=str(error),**location))
                        assembled=None
                else:
                    assembled=None
                if assembled and assembled.get('phase')=='SNAPSHOT':
                    e=assembled
                    result['fence_snapshots']+=1
                    result['aligned_snapshots']+=e.get('clockAligned')=='1' and e.get('clockSource')=='requester-local'
                    if e.get('clockAligned')!='1': result['errors'].append(dict(kind='clockAligned',message='missing alignment proof',**location))
                if '[LLSC-CANCEL]' in line and e.get('origin') in ('lockflag_clear','snoop'):
                    result['locations'].append(location)
    if snapshots.pending:
        result['errors'].append(dict(kind='snapshot-chunks',message='incomplete fence snapshot chunks'))
    verification=log/f'verify_tc{row["tc"]}.log'
    if verification.exists():
        result['verification']=verification.read_text(errors='replace')
    if row['tc'] in (254,264):
        # Every gate runs independently, retaining later gate failures hidden by
        # the production verifier's first exception. Strict assertions unchanged.
        sys.path.insert(0,str(roots/row['combo']/'tests/e2e'))
        import memory_order_verify as verify
        try:
            launch=json.loads((log/('order_manifest_tc%d.json'%row['tc'])).read_text())
            trace=verify.Trace(row['tc'], evidence, manifest=launch)
            gates=[('results',trace.results),('single_model',lambda:verify.check_single_model(trace)),
                   ('function',lambda:verify.check_monitor(trace) if row['tc']==254 else verify.check_fence_history(trace,scope=True)),
                   ('exit',lambda:verify.check_exit(trace))]
            for name,gate in gates:
                try: gate()
                except (KeyError,ValueError,TypeError,OSError) as error:
                    result['errors'].append(dict(kind='checker-'+name,message=str(error)))
            # Isolate each fence for full causal diagnostics after missing clocks.
            if row['tc']==264:
                original=trace.get
                by_fence=defaultdict(list)
                accesses_by_stream=defaultdict(list)
                children_by_stream=defaultdict(list)
                for e in original('ORDER-ACCESS'):
                    accesses_by_stream[verify.key(e,*verify.STREAM)].append(e)
                for e in original('ORDER-OBLIGATION'):
                    children_by_stream[verify.key(e,*verify.STREAM)].append(e)
                for e in original('ORDER-FENCE'):
                    if 'fenceId' in e: by_fence[verify.key(e,*verify.FENCE_ID)].append(e)
                for identity,events in by_fence.items():
                    if not any(e.get('phase')=='SNAPSHOT' and e.get('accesses') not in
                               ('none','-','') for e in events):
                        continue
                    class Single:
                        def __getattr__(self,k): return getattr(trace,k)
                        def get(self,tag):
                            if tag=='ORDER-FENCE': return events
                            if tag=='ORDER-ACCESS': return accesses_by_stream[identity[:-1]]
                            if tag=='ORDER-OBLIGATION': return children_by_stream[identity[:-1]]
                            return original(tag)
                    try: verify.check_fence_history(Single(),scope=True)
                    except (KeyError,ValueError,TypeError) as error:
                        message=str(error)
                        if message!='missing/duplicate actual per-stage fence':
                            result['errors'].append(dict(kind='fence',identity=identity,message=message))
        except (KeyError,ValueError,TypeError,OSError) as error:
            result['errors'].append(dict(kind='trace',message=str(error)))
    result['ack_nonzero']=[e for e in result.get('endpoint_states',[]) if
        e['state'].get('final')=='1' and int(e['state'].get('result_ack_streams','0'))]
    return result

def key(r):
    return tuple(r.get(k) for k in ('tc','topo','arm','actual_contract','cpu_model','rounds','seed','repetition','variant','monitor'))

def main():
    assert Path('/.dockerenv').exists()
    p=argparse.ArgumentParser();p.add_argument('--output',type=Path,required=True);p.add_argument('--roots',type=Path,required=True)
    args=p.parse_args()
    rows=json.loads((args.output/'results.json').read_text())
    # Import the common strict memory checker once; it is identical in all roots.
    sys.path.insert(0,str(args.roots/'C1234/tests/e2e'))
    import memory_order_verify
    audits=[]
    with concurrent.futures.ProcessPoolExecutor(max_workers=16) as pool:
        for result in pool.map(functools.partial(audit, roots=args.roots),rows):
            audits.append(result)
    write(args.output/'audit.json',audits)
    index={(r['combo'],key(r)):r for r in audits}
    edges={'p1':[('C0','C1')],'p2':[('C1','C12')],
           'p3':[('C0','C3'),('C12','C123')],'p4':[('C3','C34'),('C123','C1234')]}
    verdicts={}
    for patch,pairs in edges.items():
        diffs=[]
        for a,b in pairs:
            for before in audits:
                if before['combo']!=a:continue
                relevant=(before['tc'] in (241,242,246) or before['tc'] in (249,253) and before['actual_contract']=='token-pair') if patch=='p1' else before['tc']==254 if patch=='p2' else before['tc']==264 if patch=='p3' else before['tc'] in (249,253)
                if not relevant:continue
                after=index[(b,key(before))]
                diffs.append(dict(before=before['item_id'],after=after['item_id'],seed=before['seed'],
                    from_status=before['status'],to_status=after['status'],before_errors=before['errors'],after_errors=after['errors'],
                    ack_zero=not after['ack_nonzero'],aligned=after['aligned_snapshots']==after['fence_snapshots']))
        if patch=='p4':
            success=all(d['from_status']==d['to_status'] for d in diffs)
            explicit=[r for r in rows if r['combo'] in ('C34','C1234') and r['tc'] in (249,253)]
            success=success and len(explicit)==96 and all(r['entry']=='llsc-'+r['llsc_mode'] and
                r['contract']=={'legacy':'legacy-exclusive','token':'token-pair'}[r['llsc_mode']] for r in explicit)
        else: success=bool(diffs) and all(d['to_status']=='PASS' for d in diffs)
        functional=None
        if patch=='p2':
            functional=all(not any(e['kind'] in ('guest','checker-function') for e in
                           index[(b,key(r))]['errors']) for a,b in pairs for r in audits if
                           r['combo']==a and r['tc']==254)
        masked=(patch=='p2' and not success and functional)
        if patch=='p1' and not success:
            # An earlier frozen wall timeout has no ACK terminal assertion.
            # Count that as masked, never infer zero from absent snapshots.
            failed=[d for d in diffs if d['to_status']!='PASS']
            masked=bool(failed) and all(d['to_status']=='TIMEOUT' and not
                next(r for r in audits if r['item_id']==d['after'])['ack_nonzero'] for d in failed)
        verdicts[patch]=dict(verdict='有效' if success else '被遮蔽' if masked else '无效',
            functional_subverdict='有效' if functional else '无效' if functional is not None else None,
            paired_items=len(diffs),
            transitions=dict(Counter(d['from_status']+'→'+d['to_status'] for d in diffs)),differences=diffs)
    write(args.output/'verdicts.json',verdicts)
    print(json.dumps({p:{k:v for k,v in r.items() if k!='differences'} for p,r in verdicts.items()},ensure_ascii=False,indent=2))

if __name__=='__main__':main()
