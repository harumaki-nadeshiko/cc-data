#!/usr/bin/env python3
"""Run a Docker campaign command and archive measured cgroup resources every 5s."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import time


def integer(path):
    try:
        return int(Path(path).read_text().strip())
    except (OSError, ValueError):
        return None


def counters(path):
    try:
        return {key: int(value) for key, value in
                (line.split() for line in Path(path).read_text().splitlines())}
    except (OSError, ValueError):
        return {}


def sample():
    cpu = counters('/sys/fs/cgroup/cpu.stat')
    usage = cpu.get('usage_usec')
    if usage is None:
        nanos = integer('/sys/fs/cgroup/cpuacct/cpuacct.usage')
        usage = nanos / 1000 if nanos is not None else None
    memory = integer('/sys/fs/cgroup/memory.current')
    if memory is None:
        memory = integer('/sys/fs/cgroup/memory/memory.usage_in_bytes')
    peak = integer('/sys/fs/cgroup/memory.peak')
    if peak is None:
        peak = integer('/sys/fs/cgroup/memory/memory.max_usage_in_bytes')
    return dict(unix=time.time(), monotonic=time.monotonic(),
                cpu_usage_usec=usage, memory_bytes=memory, memory_peak_bytes=peak,
                cpu_throttled_usec=cpu.get('throttled_usec'),
                cpu_throttled_periods=cpu.get('nr_throttled'))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('command', nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if not Path('/.dockerenv').is_file():
        parser.error('Docker ubcc-dev:ubuntu20.04 required; no host execution')
    command = args.command[1:] if args.command[:1] == ['--'] else args.command
    if not command:
        parser.error('missing campaign command')
    # The runner owns creation/empty-directory checks; place monitor outputs next
    # to that directory until it exists, never pre-create a nonempty run output.
    args.output.parent.mkdir(parents=True, exist_ok=True)
    pending = args.output.parent / (args.output.name + '-resources.jsonl')
    summary_path = args.output.parent / (args.output.name + '-resources.json')
    initial = previous = sample()
    start = time.monotonic()
    peak_cores = peak_memory = 0
    count = 0
    with pending.open('w') as stream:
        proc = subprocess.Popen(command)
        while True:
            current = sample()
            seconds = current['monotonic'] - previous['monotonic']
            if (seconds > 0 and current['cpu_usage_usec'] is not None and
                    previous['cpu_usage_usec'] is not None):
                cores = (current['cpu_usage_usec'] - previous['cpu_usage_usec']) / 1e6 / seconds
            else:
                cores = None
            current['interval_cpu_cores'] = cores
            peak_cores = max(peak_cores, cores or 0)
            peak_memory = max(peak_memory, current['memory_bytes'] or 0,
                              current['memory_peak_bytes'] or 0)
            stream.write(json.dumps(current, sort_keys=True) + '\n')
            stream.flush()
            count += 1
            previous = current
            code = proc.poll()
            elapsed = time.monotonic() - start
            cpu_seconds = ((current['cpu_usage_usec'] - initial['cpu_usage_usec']) / 1e6
                           if current['cpu_usage_usec'] is not None and
                           initial['cpu_usage_usec'] is not None else None)
            report = dict(command=command, sample_interval_sec=5, samples=count,
                          started_unix=initial['unix'], elapsed_sec=elapsed,
                          cpu_seconds=cpu_seconds,
                          mean_cpu_cores=cpu_seconds / elapsed if cpu_seconds is not None and elapsed else None,
                          peak_interval_cpu_cores=peak_cores, peak_memory_bytes=peak_memory,
                          peak_memory_gib=peak_memory / 2**30,
                          cgroup_cpu_throttled_usec=current['cpu_throttled_usec'],
                          exit_code=code, monitor_pid=os.getpid())
            temporary = summary_path.with_suffix('.json.tmp')
            temporary.write_text(json.dumps(report, indent=2) + '\n')
            temporary.replace(summary_path)
            if code is not None:
                break
            time.sleep(5)
    if args.output.is_dir():
        pending.replace(args.output / 'resources.jsonl')
        summary_path.replace(args.output / 'resources.json')
    return code if code >= 0 else 128 - code


if __name__ == '__main__':
    raise SystemExit(main())
