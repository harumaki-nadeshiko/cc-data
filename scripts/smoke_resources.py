"""Measured CPU (jiffy deltas, not load averages) and persistent disk telemetry."""
from collections import Counter
import json
import os
from pathlib import Path
import threading
import time
import phase1_artifacts as frozen


class ResourceMonitor:
    def __init__(self, output, args):
        self.output, self.args = output, args
        self.stop = threading.Event()
        self.previous = {}
        self.last = time.monotonic()
        self.peaks = dict(peak_busy_cores=0, peak_container_busy_cores=0,
                          peak_output_bytes=0, peak_filesystem_used_bytes=0)
        self.cpu = self.cpu_ticks()

    @staticmethod
    def cpu_ticks():
        fields = list(map(int, Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
        return sum(fields), fields[3] + fields[4]

    def sample(self):
        now = time.monotonic()
        dt = now - self.last
        hz = os.sysconf('SC_CLK_TCK')
        roles, counts, current = Counter(), Counter(), {}
        for root in Path('/proc').iterdir():
            if not root.name.isdigit():
                continue
            try:
                cmd = (root / 'cmdline').read_bytes().replace(b'\0', b' ').decode(errors='replace')
                stat = (root / 'stat').read_text().rsplit(')', 1)[1].split()
                ticks, birth = int(stat[11]) + int(stat[12]), stat[19]
                key = (root.name, birth)
                role = ('gem5' if '/gem5.opt ' in cmd else 'ubio' if '/ubio ' in cmd
                    else 'networksim' if '/networksim ' in cmd else 'supervisor' if 'run_supervisor.py' in cmd
                    else 'checker' if 'verify.py' in cmd or 'checker_admission.py' in cmd
                    else 'watchdog' if 'protocol_watchdog.py' in cmd else 'log_sink' if 'protocol_log_sink.py' in cmd
                    else 'other')
                current[key] = ticks
                roles[role] += max(0, ticks - self.previous.get(key, ticks)) / hz / max(.001, dt)
                counts[role] += 1
            except (OSError, ValueError, IndexError):
                continue
        total, idle = self.cpu_ticks()
        old_total, old_idle = self.cpu
        busy = os.cpu_count() * (1 - (idle-old_idle) / max(1, total-old_total))
        state = os.statvfs(self.output)
        used = (state.f_blocks-state.f_bfree)*state.f_frsize
        output_bytes = 0
        for root in (self.output, frozen.ROOT / 'build/runs'):
            # PASS retention removes whole run directories concurrently. os.walk
            # tolerates a vanished subtree; pathlib.rglob can raise outside the
            # per-file stat guard and silently kill the telemetry thread.
            for directory, _, files in os.walk(root):
                for name in files:
                    path = Path(directory) / name
                    try:
                        if not path.is_symlink(): output_bytes += path.stat().st_size
                    except FileNotFoundError:
                        pass
        row = dict(unix=time.time(), interval_sec=dt, busy_cores=busy,
            container_busy_cores=sum(roles.values()), role_busy_cores=dict(roles),
            role_process_counts=dict(counts), load=os.getloadavg(), output_bytes=output_bytes,
            filesystem_used_bytes=used, filesystem_available_bytes=state.f_bavail*state.f_frsize,
            slots=self.args.slots, jobs=self.args.jobs, checker_jobs=self.args.checker_jobs)
        for key, value in (('peak_busy_cores', busy), ('peak_container_busy_cores', sum(roles.values())),
                           ('peak_output_bytes', output_bytes), ('peak_filesystem_used_bytes', used)):
            self.peaks[key] = max(self.peaks[key], value)
        self.peaks['latest'] = row
        frozen.write_json(self.output / 'resources.json', self.peaks)
        with (self.output / 'resources.jsonl').open('a') as stream:
            stream.write(json.dumps(row) + '\n')
        self.last, self.previous, self.cpu = now, current, (total, idle)
        tuning = self.output / 'parallelism.json'
        if tuning.exists():
            values = json.loads(tuning.read_text())
            if 'slots' in values and 17 <= int(values['slots']) <= 512:
                self.args.slots = int(values['slots'])

    def run(self):
        while not self.stop.wait(5):
            self.sample()

    def __enter__(self):
        self.sample()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set(); self.thread.join(); self.sample()
