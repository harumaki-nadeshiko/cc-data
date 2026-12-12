"""Stop an invalid sample via exact ps PIDs and its dedicated subreapers."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

assert Path('/.dockerenv').exists(), 'Docker required'
output = Path(sys.argv[1])
reason = sys.argv[2]
text = subprocess.run(['ps', '-eo', 'pid,args'], text=True, stdout=subprocess.PIPE, check=True).stdout
rows = [(int(p[0]), p[1]) for line in text.splitlines()[1:]
        for p in [line.strip().split(None, 1)] if len(p) == 2]
schedulers = [pid for pid, cmd in rows if cmd.startswith('python3 scripts/run_liveness_sample.py --output ' + str(output) + ' ')]
supervisors = [pid for pid, cmd in rows if cmd.startswith('/usr/bin/python3 /workspace/scripts/run_supervisor.py ') and
               '/workspace/' + str(output) + '/runs/' in cmd]
(output / 'aborted-before-ps.txt').write_text(text)
(output / 'ABORTED.json').write_text(json.dumps(dict(status='ERROR', reason=reason,
    scheduler_pids=schedulers, supervisor_pids=supervisors, time=time.time()), indent=2))
for pid in schedulers: os.kill(pid, signal.SIGSTOP)
for pid in supervisors:
    try: os.kill(pid, signal.SIGUSR1)
    except ProcessLookupError: pass
deadline = time.monotonic() + 45
while time.monotonic() < deadline:
    live = []
    for pid in supervisors:
        try: os.kill(pid, 0); live.append(pid)
        except ProcessLookupError: pass
    # Scheduler is stopped, so direct supervisor zombies wait for scheduler reap.
    if all(Path('/proc/%d/stat' % pid).read_text().split(')')[1].split()[0] == 'Z' for pid in live): break
    time.sleep(.2)
after = subprocess.run(['ps', '-eo', 'pid,args'], text=True, stdout=subprocess.PIPE, check=True).stdout
(output / 'aborted-after-ps.txt').write_text(after)
for pid in schedulers:
    os.kill(pid, signal.SIGTERM)
    os.kill(pid, signal.SIGCONT)
