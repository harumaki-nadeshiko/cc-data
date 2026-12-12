#!/usr/bin/env python3
"""Wait for an exact Docker build PID and report a bounded log suffix."""
import os
from pathlib import Path
import sys
import time
assert Path('/.dockerenv').exists()
pid, seconds = map(int, sys.argv[1:3])
deadline = time.monotonic()+seconds
while Path(f'/proc/{pid}').exists() and time.monotonic()<deadline:
    time.sleep(2)
log = Path(sys.argv[3])
print('running=', Path(f'/proc/{pid}').exists())
print('\n'.join(log.read_text(errors='replace').splitlines()[-25:]))
