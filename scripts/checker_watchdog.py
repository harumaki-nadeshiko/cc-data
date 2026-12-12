"""Tooling-only inactivity clock. Bytes/events/I/O, never ticks or RSS."""
import json
from pathlib import Path
import time


DECODE_PHASES = {'streaming-native', 'streaming-decode', 'streaming-authenticate', 'gzip-decode'}


class CheckerWatchdog:
    def __init__(self, root, stall_sec=900, decode_stall_sec=None):
        self.root = Path(root)
        self.stall_sec = stall_sec
        # Separate startup/decode inactivity bound, NOT a total decode deadline.
        self.decode_stall_sec = (max(stall_sec, 300) if decode_stall_sec is None
                                 else decode_stall_sec)
        if min(self.stall_sec, self.decode_stall_sec) <= 0:
            raise ValueError('checker inactivity bounds must be positive')
        self.phase = 'start'
        self.last = 0
        self.io_seen = {}

    def observe(self, now=None, pids=()):
        now = time.monotonic() if now is None else now
        for path in (self.root / 'checker-progress.json', self.root / 'streaming/progress.json'):
            try:
                row = json.loads(path.read_text())
                stamp = float(row['monotonic'])
                if self.last <= stamp <= now:
                    self.last, self.phase = stamp, row['phase']
            except (OSError, ValueError, KeyError, TypeError):
                pass
        # A frontend polls /proc while the native helper runs. Those reads are
        # NOT decoder activity and must not hide a hung native helper.
        native_pids = set()
        for path in (self.root / 'checker-pid.json', self.root / 'streaming/checker-pid.json'):
            try:
                native_pids.add(int(json.loads(path.read_text())['pid']))
            except (OSError, ValueError, KeyError, TypeError):
                pass
        # verify.py may put standalone output in private scratch rather than
        # root/streaming. Exact supervisor-owned PIDs still identify its helper.
        for pid in pids:
            try:
                argv = (Path('/proc') / str(pid) / 'cmdline').read_bytes().split(b'\0')
                if argv and argv[0].endswith(b'/streaming_order_checker'):
                    native_pids.add(pid)
            except OSError:
                pass
        for pid in native_pids or set(pids):
            try:
                proc = Path('/proc') / str(pid)
                birth = proc.joinpath('stat').read_text().rsplit(')', 1)[1].split()[19]
                io = dict(line.split(':', 1) for line in proc.joinpath('io').read_text().splitlines())
                counters = tuple(int(io[k]) for k in ('rchar', 'wchar', 'read_bytes', 'write_bytes'))
                key = (pid, birth)
                previous = self.io_seen.get(key)
                self.io_seen[key] = counters
                if previous is not None and any(a > b for a, b in zip(counters, previous)):
                    self.last = now
            except (OSError, ValueError, IndexError, KeyError):
                pass

    def remaining(self, now, entered):
        budget = self.decode_stall_sec if self.phase in DECODE_PHASES else self.stall_sec
        return budget - (now - max(entered, self.last))


def termination_kind(returncode):
    import signal
    if returncode < 0:
        sig = -returncode
    elif returncode >= 128:
        sig = returncode - 128
    else:
        return 'exited-without-verdict'
    crashes = {signal.SIGSEGV, signal.SIGABRT, signal.SIGBUS, signal.SIGILL, signal.SIGFPE}
    return 'crashed' if sig in crashes else 'terminated-externally'
