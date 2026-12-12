#!/usr/bin/env python3
"""Admit strict SQLite checkers against the actual unified scratch filesystem."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import subprocess
import time


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('command', nargs=argparse.REMAINDER)
    args = p.parse_args()
    root = Path(os.environ['EP_CHECKER_SCRATCH_ROOT'])
    root.mkdir(parents=True, exist_ok=True)
    slots = int(os.environ.get('EP_CHECKER_JOBS', '1'))
    reserve = int(os.environ.get('EP_DISK_RESERVE_BYTES', str(32 * 2**30)))
    # A checker gate is not checker execution and never fabricates VM progress.
    locks = root.parent / 'admission'
    locks.mkdir(exist_ok=True)
    chosen = None
    while chosen is None:
        for index in range(slots):
            stream = (locks / ('slot-%d.lock' % index)).open('a+')
            try:
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
                chosen = stream
                break
            except BlockingIOError:
                stream.close()
        if chosen is None: time.sleep(1)
    with chosen:
        state = os.statvfs(root)
        free = state.f_bavail * state.f_frsize
        if free < reserve:
            print('ERROR(tooling): scratch admission free=%d reserve=%d; inconclusive' % (free, reserve), flush=True)
            return 125
        receipt = Path(os.environ['LOG_BASE']) / 'scratch-admission.json'
        receipt.write_text(json.dumps(dict(root=str(root), device=root.stat().st_dev,
            free_bytes=free, reserve_bytes=reserve, slots=slots)))
        stages = Path(os.environ['LOG_BASE']) / 'stage_receipts.jsonl'
        with stages.open('a') as stream:
            stream.write(json.dumps(dict(phase='checker_begin', monotonic=time.monotonic(), unix=time.time())) + '\n')
        command = args.command[1:] if args.command[:1] == ['--'] else args.command
        return subprocess.run(command).returncode


if __name__ == '__main__': raise SystemExit(main())
