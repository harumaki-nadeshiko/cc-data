"""P4 entry: reuse the actual Tigon/CHI configuration without modifying P1/P2.

The P3 syscall device is activated inside sim_config.py. Record that final
environment too: Popen's environment alone is not the final gem5 environment.
"""
import atexit
import json
import os
from pathlib import Path
import m5

root = Path(__file__).resolve().parents[2]


def final_environment():
    out = Path(m5.options.outdir)
    out.mkdir(parents=True, exist_ok=True)
    (out / 'final-environment.json').write_text(json.dumps(dict(os.environ), indent=2) + '\n')


atexit.register(final_environment)
config = root / 'apps/tigon/sim_config.py'
source = config.read_text()
anchor = "socket_env = ', \"TIGON_DSM_SOCKETS=%d\"' % sockets if sockets > 1 else ''"
assert source.count(anchor) == 1
source = source.replace(anchor, anchor +
    "\nsocket_env += ', \"TIGON_SEED=%d\"' % int(os.environ['TIGON_SEED'])")
anchor = "exec(compile(source, str(config), 'exec'), dict(__file__=str(config), __name__='__m5_main__'))"
assert source.count(anchor) == 1
source = source.replace(anchor, 'final_environment()\n' + anchor)
# Inject only into P4's in-memory config. Tigon/P1/P2 configuration files stay
# frozen. Replace the local-only drain with P4's distributed lifetime manager.
needle = "source = source.replace('print(\"DSM SIM EXIT\",',\n            drain_code + '\\nprint(\"DSM SIM EXIT\",')"
assert source.count(needle) == 1
replacement = '''drain_code = """
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent/'phase4'))
from quiescence import run as p4_quiesce
p4_quiesce(m5, system, args.node, args.num_nodes, event)
"""
        ''' + needle
if os.environ.get('P4_QUIESCENCE_DIR'):
    source = source.replace(needle, replacement)
exec(compile(source, str(config), 'exec'),
     dict(__file__=str(config), __name__='__m5_main__', final_environment=final_environment))
