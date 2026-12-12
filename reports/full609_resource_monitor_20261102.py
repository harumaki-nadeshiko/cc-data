"""Independent Docker campaign telemetry, robust against retention deletion."""
import json
import os
from pathlib import Path
import time

ROOT = Path('/work/logs/full609-streaming-20261102')
HZ = os.sysconf('SC_CLK_TCK')


def cpu():
    f = list(map(int, Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    return sum(f), f[3] + f[4]


def usage():
    path = Path('/sys/fs/cgroup/cpu.stat')
    if path.exists():
        return int(dict(line.split() for line in path.read_text().splitlines())['usage_usec']) / 1e6
    return int(Path('/sys/fs/cgroup/cpuacct/cpuacct.usage').read_text()) / 1e9


def size(root):
    total = 0
    for parent, dirs, files in os.walk(root):
        for name in files:
            try:
                p = Path(parent) / name
                if not p.is_symlink():
                    total += p.stat().st_size
            except FileNotFoundError:
                pass
    return total


peaks = dict(peak_host_busy_cores=0, peak_cgroup_busy_cores=0, peak_checker_jobs=0,
             peak_native_checker_jobs=0, peak_output_bytes=0, peak_filesystem_used_bytes=0,
             minimum_disk_available_bytes=2**64, samples=0)
old_cpu, old_usage, old_time = cpu(), usage(), time.monotonic()
while True:
    time.sleep(5)
    now, u, c = time.monotonic(), usage(), cpu()
    dt = now - old_time
    checkers = native = 0
    for p in Path('/proc').iterdir():
        if not p.name.isdigit():
            continue
        try:
            a = (p / 'cmdline').read_bytes().split(b'\0')
            checkers += any(v.endswith(b'/verify.py') for v in a)
            native += bool(a and a[0].endswith(b'/streaming_order_checker'))
        except OSError:
            pass
    fs = os.statvfs(ROOT)
    row = dict(unix=time.time(), interval_sec=dt,
        host_busy_cores=os.cpu_count()*(1-(c[1]-old_cpu[1])/max(1,c[0]-old_cpu[0])),
        cgroup_busy_cores=(u-old_usage)/dt, checker_jobs=checkers, native_checker_jobs=native,
        output_bytes=size(ROOT) + sum(size(p) for p in Path('/work/build/runs').glob('p1-*')),
        filesystem_used_bytes=(fs.f_blocks-fs.f_bfree)*fs.f_frsize,
        disk_available_bytes=fs.f_bavail*fs.f_frsize)
    for a,b in (('peak_host_busy_cores','host_busy_cores'),('peak_cgroup_busy_cores','cgroup_busy_cores'),
                ('peak_checker_jobs','checker_jobs'),('peak_native_checker_jobs','native_checker_jobs'),
                ('peak_output_bytes','output_bytes'),('peak_filesystem_used_bytes','filesystem_used_bytes')):
        peaks[a] = max(peaks[a],row[b])
    peaks['minimum_disk_available_bytes'] = min(peaks['minimum_disk_available_bytes'],row['disk_available_bytes'])
    peaks['samples'] += 1
    peaks['latest'] = row
    with (ROOT/'resource-telemetry.jsonl').open('a') as f:
        f.write(json.dumps(row)+'\n')
    tmp = ROOT/'resource-telemetry.json.tmp'
    tmp.write_text(json.dumps(peaks,indent=2))
    tmp.replace(ROOT/'resource-telemetry.json')
    old_cpu, old_usage, old_time = c,u,now
    if json.loads((ROOT/'summary.json').read_text()).get('final'):
        break
