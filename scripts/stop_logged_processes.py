#!/usr/bin/env python3
"""Stop exact owned producers first; allow pipe readers to seal gzip before reap."""
import argparse
import os
from pathlib import Path
import signal
import subprocess
import time


def rows():
    text = subprocess.check_output(['ps', '-eo', 'pid=,ppid=,stat=,args='], text=True)
    return text, {int(f[0]): (int(f[1]), f[2], f[3]) for line in text.splitlines()
                  for f in [line.split(None, 3)] if len(f) == 4}


def stop(roots, receipt, grace=10):
    # The mandatory unfiltered receipt precedes every exact-PID termination.
    receipt.write_text(subprocess.check_output(['ps', '-eo', 'pid,args'], text=True))
    _, table = rows()
    owned = set(roots)
    while True:
        expanded = owned | {p for p, (parent, _, _) in table.items() if parent in owned}
        if expanded == owned: break
        owned = expanded
    owned.discard(os.getpid())
    sinks = {p for p in owned if p in table and 'scripts/protocol_log_sink.py' in table[p][2]}
    wrappers = {p for p in owned if p in table and
                ('bash' in table[p][2].split()[0] or 'run_supervisor.py' in table[p][2])}
    producers = owned - sinks - wrappers
    def live(pids):
        _, current = rows()
        return {p for p in pids if p in current and not current[p][1].startswith('Z')}
    def send(pids, sig):
        for p in sorted(live(pids), reverse=True):
            try: os.kill(p, sig)
            except ProcessLookupError: pass
    send(producers, signal.SIGTERM)
    deadline = time.monotonic() + grace
    while live(producers) and time.monotonic() < deadline: time.sleep(.05)
    send(producers, signal.SIGKILL)
    # Wrappers close writer FDs and wait for sinks. Never kill sinks while their
    # producers can still write an authoritative compressed stream.
    deadline = time.monotonic() + grace
    while live(owned) and time.monotonic() < deadline: time.sleep(.05)
    send(wrappers, signal.SIGKILL)
    deadline = time.monotonic() + grace
    while live(sinks) and time.monotonic() < deadline: time.sleep(.05)
    send(sinks, signal.SIGKILL)
    with receipt.open('a') as stream:
        stream.write(subprocess.check_output(['ps', '-eo', 'pid,args'], text=True))


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--receipt', type=Path, required=True)
    p.add_argument('pids', nargs='+', type=int)
    args = p.parse_args()
    if not Path('/.dockerenv').exists(): p.error('Docker required')
    stop(args.pids, args.receipt)
