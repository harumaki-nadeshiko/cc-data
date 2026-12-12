"""Start attribution before workload, keeping the frozen workload command intact."""
import os
from pathlib import Path
import subprocess
import sys

assert Path('/.dockerenv').exists()
root=Path('/work');dest=root/'attribution';dest.mkdir(exist_ok=False)
with (dest/'collector.log').open('w') as log:
    collector=subprocess.Popen(['python3','apps/tigon/ru_memory_attribution.py','--interval','15'],stdout=log,stderr=subprocess.STDOUT)
    rc=subprocess.call(['python3','apps/tigon/ru_campaign.py']+sys.argv[1:])
    (dest/'stop-collection').touch()
    collector.wait(timeout=120)
raise SystemExit(rc)
