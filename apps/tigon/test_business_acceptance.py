from pathlib import Path
import json
import time
from business_acceptance import CleanupRounds,oom_gate,outstanding_records
assert Path('/.dockerenv').exists()
out=Path(__file__).resolve().parents[2]/'build/tigon'/('a-p0-tests-'+str(time.time_ns()))
out.mkdir()
c=CleanupRounds(4)
assert [c.step() for _ in range(5)]==[False,False,False,True,True]
assert c.rounds==4
assert oom_gate([{'memory.events':{'oom':0,'oom_kill':0}}])
assert not oom_gate([{'memory.events':{'oom':1,'oom_kill':0}}])
assert not oom_gate([{'memory.events':{'oom':0,'oom_kill':1}}])
assert not oom_gate([{'memory.events':None}])
assert not oom_gate([])
records=outstanding_records({'ep':{'state':{'blocked':'pa=0x1000 reqId=42 phase=read home=0 requester=1'}}})
assert records[0]['reqId']=='42' and records[0]['owner'].startswith('UNAVAILABLE:')
(out/'result.json').write_text(json.dumps(dict(status='PASS',scope='helper unit tests only; no ReadReq injection',rounds=c.rounds),indent=2))
print(out)
