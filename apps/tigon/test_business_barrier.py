"""Contract check for the end barrier. The executable path is exercised by P0/P1."""
from pathlib import Path
assert Path('/.dockerenv').exists(), 'Docker required'
root=Path(__file__).resolve().parents[2]
header=(root/'apps/tigon/business_barrier.h').read_text()
runner=(root/'apps/tigon/run_sim.py').read_text()
sim=(root/'apps/tigon/sim_config.py').read_text()
assert 'sync_wait' in header and 'svc #0' in header
assert 'TIGON_BUSINESS_BARRIER' not in header
assert 'node%d.arrived' not in header and '/release' not in header
assert 'TIGON_BUSINESS_BARRIER' not in sim
assert 'snapshot.request-' not in runner
assert 'P6 BUSINESS BARRIER node=%d .*state=%s' in runner
print('PASS end barrier uses SyncWaitManager; runner observes only')
