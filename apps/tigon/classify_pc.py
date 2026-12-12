"""Conservative symbol/line classification of periodic PC snapshots.

This is sampled occupancy, never a percentage of committed instructions. A
thread's 'last syscall' is not treated as evidence it is still inside a syscall.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import subprocess


def classify(binary, files, output):
    samples = [json.loads(x) for p in files for x in p.read_text().splitlines()]
    pcs = sorted({s['pc'] for s in samples if s.get('status') in ('0','1') and int(s['pc'],16)})
    symbols = {}
    if pcs:
        result = subprocess.run(['aarch64-linux-gnu-addr2line','-f','-C','-e',str(binary)],
                                input='\n'.join(pcs)+'\n',text=True,capture_output=True,check=True)
        lines = result.stdout.splitlines()
        for i,pc in enumerate(pcs):
            function, location = lines[2*i:2*i+2]
            if any(x in function.lower() for x in ('futex','pthread','nanosleep','sched_yield')):
                category = 'syscall_pthread_wait_code'
            elif '/apps/dsm/' in location or 'tigon_dsm::' in function:
                category = 'dsm_adapter_code_not_address_access_count'
            elif any('/'+x+'/' in location for x in ('benchmark','core','protocol')) or 'star::' in function:
                category = 'tigon_db_engine'
            elif function == '??':
                category = 'unresolved'
            else:
                category = 'libc_allocator_loader_or_other'
            symbols[pc] = dict(function=function,location=location,category=category)
    counts = Counter()
    for s in samples:
        if s.get('status') == '1':
            category='suspended_reason_not_proven'
        elif s.get('status') != '0':
            category='inactive_or_halted'
        else:
            category=symbols.get(s['pc'],{}).get('category','unresolved')
        counts[category]+=1
    output.write_text(json.dumps(dict(sample_counts=dict(counts),symbols=symbols,
        interpretation='periodic sim-time occupancy samples, not instruction shares',
        missing='DSM target addresses, coherence causality, exact syscall wait attribution'),indent=2)+'\n')


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('run',type=Path);p.add_argument('--binary',type=Path,required=True)
    a=p.parse_args();classify(a.binary,list(a.run.glob('gem5-*-pc.jsonl')),a.run/'pc_classification.json')
