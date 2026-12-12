"""Validate frozen snapshot caps without changing candidate or run receipts."""
from pathlib import Path
import json,hashlib
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2];b=root/'build/tigon/p1-s05-sealed-20261124'
out=b/'validation';out.mkdir(exist_ok=False)
results=[]
for case in json.loads((b/'verification-summary.json').read_text()):
    errors=[];trunc=[]
    for p in (b/case['label']/'responsibility-snapshots').glob('*.jsonl'):
        assert p.stat().st_size<2*1024*1024
        for r in map(json.loads,p.read_text().splitlines()):
            if 'emitted' not in r:continue
            name=r['collection'];cap=256
            if name=='entries_summary':cap=1024
            elif name in ('orderChildren','pendingByReqId','reliableOutputs','deferredControls','reliableResponses','pendingHAOutputs','expectedResponses','wireRequests'):cap=512
            elif name=='pendingGrantReads':cap=32
            elif name in ('slots','bucketStates','rmwCreditWaiters'):cap=128
            elif name=='deferred':cap=256 # production fixed-array bound is no larger
            if r['emitted']>cap:errors.append(dict(file=p.name,collection=name,cap=cap,row=r))
            if r['truncated']:trunc.append(dict(file=p.name,**r))
    assert not errors,errors
    results.append(dict(label=case['label'],cap_verified=True,truncations=trunc,
        business_status=case['status'],snapshot_complete=case['snapshot_verified'],
        acceptance='PASS' if case['snapshot_verified'] else 'NONPASS_SNAPSHOT_MISSING'))
(out/'caps.json').write_text(json.dumps(results,indent=2)+'\n')
(out/'sha256.json').write_text(json.dumps({'caps.json':hashlib.sha256((out/'caps.json').read_bytes()).hexdigest()},indent=2)+'\n')
print(json.dumps(results,indent=2))
