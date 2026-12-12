#!/usr/bin/env python3
"""Per-run Linux subreaper. Exact (pid,starttime) ownership, durable receipts."""
import argparse
import ctypes
import json
import os
from pathlib import Path
import signal
import subprocess
import time
import shutil
from checker_watchdog import CheckerWatchdog


def identity(pid):
    try:
        text = Path('/proc/%d/stat' % pid).read_text()
        values = text[text.rindex(')') + 2:].split()
        return int(values[19]), int(values[1]), values[0]
    except (OSError, ValueError, IndexError):
        return None


def census():
    text = subprocess.run(['ps', '-eo', 'pid,ppid,args'], text=True,
                          stdout=subprocess.PIPE, check=True).stdout
    return text, {int(v[0]): int(v[1]) for line in text.splitlines()[1:]
                  for v in [line.split(None, 2)] if len(v) >= 2}


def main():
    p = argparse.ArgumentParser()
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--disk-reserve-bytes', type=int, default=int(os.environ.get('EP_DISK_RESERVE_BYTES', 32 * 2**30)))
    p.add_argument('command', nargs=argparse.REMAINDER)
    args = p.parse_args()
    if not Path('/.dockerenv').exists(): p.error('Docker required')
    if ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0):
        raise OSError(ctypes.get_errno(), 'PR_SET_CHILD_SUBREAPER')
    requested = []
    signal.signal(signal.SIGUSR1, lambda *_: requested.append(True))
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    child = subprocess.Popen(command)
    owned, receipts = {}, []
    stopped, stage = None, 0
    result = None
    checker_watch = CheckerWatchdog(args.output, float(os.environ.get('EP_CHECKER_STALL_SEC', '900')),
                                   float(os.environ.get('EP_CHECKER_DECODE_STALL_SEC', '900')))
    checker_wait_started = None
    receipt_path = args.output / 'supervisor-receipts.jsonl'
    with receipt_path.open('a', buffering=1) as stream:
        def receipt(**values):
            stream.write(json.dumps(dict(monotonic=time.monotonic(), **values)) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        while True:
            text, parents = census()
            family = {os.getpid()}
            for pid, birth in owned.items():
                current = identity(pid)
                if current and current[0] == birth: family.add(pid)
            while True:
                expanded = family | {pid for pid, parent in parents.items() if parent in family}
                if expanded == family: break
                family = expanded
            for pid in family - {os.getpid()}:
                current = identity(pid)
                if current and pid not in owned:
                    owned[pid] = current[0]
                    receipt(event='adopted', pid=pid, starttime=current[0])
            # Never waitpid(-1) in the shared scheduler: this dedicated process
            # has no unrelated run's children. Direct Popen is reaped separately.
            result = child.poll()
            for pid, birth in list(owned.items()):
                if pid == child.pid:
                    if result is not None:
                        receipt(event='exit_observed', pid=pid, starttime=birth, code=result)
                        receipt(event='reaped', pid=pid, starttime=birth)
                        del owned[pid]
                    continue
                try:
                    got, status = os.waitpid(pid, os.WNOHANG)
                except ChildProcessError:
                    got = 0
                current = identity(pid)
                if got or current is None or current[0] != birth:
                    receipt(event='exit_observed', pid=pid, starttime=birth)
                    receipt(event='reaped' if got else 'reaped_by_parent', pid=pid, starttime=birth)
                    del owned[pid]
            checker_pids = []
            for pid in owned:
                try:
                    cmd = Path('/proc/%d/cmdline' % pid).read_bytes()
                    if any(name in cmd for name in (b'/verify.py', b'streaming_order_checker', b'check_streaming_order.py')):
                        checker_pids.append(pid)
                except OSError:
                    pass
            checker_watch.observe(pids=checker_pids)
            if (requested or result is not None) and stopped is None:
                if checker_wait_started is None:
                    checker_wait_started = checker_watch.last or time.monotonic()
                if not checker_pids or checker_watch.remaining(time.monotonic(), checker_wait_started) <= 0:
                    stopped = time.monotonic()
                    (args.output / 'processes-before-stop.txt').write_text(text)
            # Resource protection is shared free space, never a trace-size kill.
            # Leave room for gzip footers, durable verdicts and cleanup receipts.
            if stopped is None:
                free = shutil.disk_usage(args.output).free
                if free < args.disk_reserve_bytes:
                    failure = dict(status='ERROR', resource_result='DISK',
                                   reason='ERROR_RESOURCE_DISK: real disk reserve reached',
                                   free_bytes=free, reserve_bytes=args.disk_reserve_bytes)
                    (args.output / 'resource-failure.json').write_text(json.dumps(failure))
                    requested.append(True)
                    stopped = time.monotonic()
                    (args.output / 'processes-before-stop.txt').write_text(text)
            if stopped is not None:
                elapsed = time.monotonic() - stopped
                next_stage = 1 if elapsed < 2 else 2 if elapsed < 5 else 3
                if next_stage != stage:
                    stage = next_stage
                    # Writers first, reader drain second, direct shell last.
                    for pid, birth in sorted(owned.items(), key=lambda row: row[0] == child.pid):
                        current = identity(pid)
                        if not current or current[0] != birth: continue
                        try: cmd = Path('/proc/%d/cmdline' % pid).read_bytes()
                        except OSError: cmd = b''
                        reader = b'protocol_watchdog.py' in cmd or b'verify.py' in cmd
                        if stage == 1 and (reader or pid == child.pid): continue
                        sig = signal.SIGKILL if stage == 3 else signal.SIGTERM
                        try:
                            os.kill(pid, sig)
                            receipt(event='signal_sent', pid=pid, starttime=birth, signal=int(sig))
                        except ProcessLookupError: pass
                if elapsed >= 30 and owned:
                    details = []
                    for pid, birth in owned.items():
                        item = dict(pid=pid, starttime=birth)
                        for name in ('stat', 'status', 'wchan'):
                            try: item[name] = Path('/proc/%d/%s' % (pid, name)).read_text()
                            except OSError: pass
                        details.append(item)
                    (args.output / 'cleanup-error.json').write_text(json.dumps(dict(
                        status='ERROR_CLEANUP_TIMEOUT', survivors=details), indent=2))
                    # Remain alive to reap; the scheduler records cleanup error
                    # without overwriting its already durable primary verdict.
            if result is not None and not owned:
                after, _ = census()
                (args.output / 'processes-after-stop.txt').write_text(after)
                (args.output / 'supervisor-result.json').write_text(json.dumps(dict(
                    exit_code=result, remaining_pids=[], stopped=stopped is not None)))
                return result if result >= 0 else 128 - result
            time.sleep(.1)


if __name__ == '__main__':
    raise SystemExit(main())
