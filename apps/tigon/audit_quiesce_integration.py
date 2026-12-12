"""Docker-only source-contract audit. A blocked contract is never a PASS.

This checks the specific integration prerequisites that a blanket seal or a
Python simulate-after-drain loop would violate. It does not run a simulation.
"""
from pathlib import Path
import hashlib
import json
import time

assert Path('/.dockerenv').exists(), 'Docker required'
root=Path(__file__).resolve().parents[2]
paths={
    'ep': 'build/tigon/isolated/gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc',
    'simulate': 'build/tigon/isolated/gem5/src/python/m5/simulate.py',
    'sequencer': 'build/tigon/isolated/gem5/src/mem/ruby/system/Sequencer.cc',
    'identity': 'protocol/QuiesceIdentity.hh',
    'ubio': 'modules/ubiomodule/ubio_main.cc',
}
texts={k:(root/p).read_text() for k,p in paths.items()}
checks=[
    ('wire_identity_allocated_at_miss', 'ep', 'reqIdVal = makeRequesterReqId(_nodeId, _epochCounter);'),
    ('pending_read_created_after_allocation', 'ep', '_pendingReadTxns.emplace(homePa, txn);'),
    ('simulate_automatically_resumes_drained_system', 'simulate', '_drain_manager.resume()'),
    ('drain_advances_monitor_generation', 'sequencer', 'advanceContextGeneration("drain");'),
    ('seal_rejects_unknown_wire_identity', 'identity', 'if(sealed_[k.node*sockets_+k.socket])'),
    ('post_exit_home_drop_still_present', 'ubio', 'if (gem5Done && !homeRecovery'),
]
evidence=[]
for name,key,needle in checks:
    lines=[n for n,l in enumerate(texts[key].splitlines(),1) if needle in l]
    if not lines: raise RuntimeError('Source changed; manually review contract: '+name)
    evidence.append(dict(name=name,file=paths[key],lines=lines,needle=needle))
out=root/'build/tigon'/('bounded-quiesce-integration-audit-'+str(time.time_ns()))
out.mkdir(exist_ok=False)
receipt=dict(status='BLOCKED_NOT_INTEGRATED',evidence=evidence,
    required_changes=[
        'Reserve bounded root-to-child identity descriptors before sealing; validate causal children without admitting new roots.',
        'Implement an explicit service-only event/drain contract, not automatic full-system resume.',
        'Provide receiver-acknowledged multihop watermarks before close authorization.',
    ],sha256={p:hashlib.sha256((root/p).read_bytes()).hexdigest() for p in paths.values()})
(out/'receipt.json').write_text(json.dumps(receipt,indent=2)+'\n')
print(out)
print(json.dumps(receipt,indent=2))
raise SystemExit(2)
