#!/usr/bin/env python3
"""Docker-only TC260/264 streaming front end; old metadata/exit checks unchanged."""
import argparse
import json
import os
from pathlib import Path
import resource
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests/e2e'))
from closed_evidence import ToolingError, disk_directory, memory_limit, progress
from checker_watchdog import termination_kind


def check(tc, paths, output, max_rss_mib=768, manifest=None, launch=False, binary=None):
    """Read each archive once; authenticate even after a determinate rejection."""
    if not Path('/.dockerenv').exists():
        raise ToolingError('Docker required')
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    disk_directory(output)
    started = time.monotonic()
    binary = Path(binary or ROOT / 'build/streaming_order_checker')
    if not binary.is_file():
        raise ToolingError('missing native streaming helper; build scripts/build_streaming_checker.sh in Docker')
    if manifest is None:
        # CLI text inputs normally have a launch, but the merge needs its scope
        # before opening producer streams. Read only bounded small simout/meta.
        from bounded_logs import lines
        from memory_order_verify import fields
        for path in paths:
            if path.name.startswith('simout') or path.name == 'launch.txt':
                for line in lines(path):
                    if '[ORDER-LAUNCH]' in line or '[ORDER-META]' in line:
                        manifest = fields(line)
                        break
                if manifest is not None:
                    break
    if manifest is None:
        raise ToolingError('streaming front end requires explicit run configuration')
    c = {k: str(v) for k, v in manifest.items()}
    with tempfile.TemporaryDirectory(prefix='stream-check-', dir=output) as temporary:
        tmp = Path(temporary)
        disk_directory(tmp)
        metadata, native = tmp / 'metadata.log', output / 'native.json'
        native.unlink(missing_ok=True)  # a prior invocation is not this process's verdict
        command = [str(binary), '--tc', str(tc), '--scratch', str(tmp),
                   '--metadata', str(metadata), '--result', str(native),
                   '--max-rss-mib', str(max_rss_mib)]
        for k in ('nodes', 'sockets', 'threads', 'rounds', 'domain', 'variant'):
            command += ['--' + k, c.get(k, '1')]
        paths = list(dict.fromkeys(Path(p).resolve() for p in paths))
        receipts = []
        if launch:
            launch_path = tmp / 'launch.txt'
            launch_path.write_text('[ORDER-LAUNCH] ' + ' '.join('%s=%s' % (k, v) for k, v in c.items()) + '\n')
            paths.insert(0, launch_path)
        for path in paths:
            receipt = path.with_name(path.name + '.archive.json')
            if path.suffix == '.gz':
                # The native reader understands plain text and zstd, not gzip.
                # Decode losslessly on real scratch disk; gzip validates CRC
                # and EOF before any checker verdict can be accepted.
                import gzip
                decoded = tmp / ('gzip-%d.log' % len(command))
                decoded_bytes, published = 0, 0
                with gzip.open(path, 'rb') as source, decoded.open('wb') as target:
                    while True:
                        chunk = source.read(1024 * 1024)
                        if not chunk:
                            break
                        target.write(chunk)
                        decoded_bytes += len(chunk)
                        if time.monotonic() - published >= 1:
                            progress('gzip-decode', decoded_bytes)
                            published = time.monotonic()
                command += ['--file', str(decoded), '-', '0']
            elif path.suffix == '.zst':
                if not receipt.is_file():
                    raise ToolingError('missing archive receipt: ' + str(path))
                entry = json.loads(receipt.read_text())
                command += ['--file', str(path), entry['sha256'], str(entry['decoded_bytes'])]
                receipts.append(dict(source=str(path), **entry))
            else:
                command += ['--file', str(path), '-', '0']
        (output / 'command.json').write_text(json.dumps(command, indent=2))
        import hashlib
        (output / 'implementation.json').write_text(json.dumps(dict(
            binary_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),
            source_sha256=hashlib.sha256((ROOT / 'tools/streaming_order_checker.cc').read_bytes()).hexdigest(),
            frontend_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest()), indent=2))
        progress('streaming-native', 0)
        with (output / 'native.log').open('w') as log:
            proc = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
            (output / 'checker-pid.json').write_text(json.dumps(dict(pid=proc.pid)))
            high = 0
            while proc.poll() is None:
                try:
                    for line in Path('/proc/%d/status' % proc.pid).read_text().splitlines():
                        if line.startswith('VmHWM:'):
                            high = max(high, int(line.split()[1]))
                except FileNotFoundError:
                    pass
                time.sleep(0.05)
        if not native.is_file():
            kind = termination_kind(proc.returncode)
            detail = dict(kind=kind, returncode=proc.returncode, pid=proc.pid)
            (output / 'checker-termination.json').write_text(json.dumps(detail))
            raise ToolingError('native checker %s (exit=%s) without result; last VmHWM=%s KiB' % (kind, proc.returncode, high))
        stats = json.loads(native.read_text())
        expected_code = {'PASS': 0, 'FAIL': 1, 'ERROR(tooling)': 2}.get(stats.get('verdict'))
        if proc.returncode != expected_code:
            raise ToolingError('native checker %s (exit=%s), result/exit mismatch' %
                              (termination_kind(proc.returncode), proc.returncode))
        high = max(high, stats['vm_hwm_kib'])
        stats['archive_count'] = len(receipts)
        # Use exactly the previous checks for configuration, roles, round and
        # terminal counters, O3 manifests/precheck, injection arming, final state.
        # Only fence verification has moved to the incremental native engine.
        from memory_order_verify import Trace, check_single_model, check_exit
        from bounded_logs import lines
        trace = None
        try:
            if stats['verdict'] != 'ERROR(tooling)':
                def metadata_lines():
                    for index, line in enumerate(lines(metadata), 1):
                        if index % 4096 == 0:
                            progress('streaming-metadata', index)
                        yield line
                progress('streaming-metadata', 0)
                trace = Trace(tc, metadata_lines())
                trace.results()
                if tc == 264:
                    check_single_model(trace)
                check_exit(trace)
        except (OSError, sqlite3.Error, MemoryError, EOFError) as error:
            stats.update(verdict='ERROR(tooling)', message=type(error).__name__ + ': ' + str(error))
        except (KeyError, ValueError, TypeError) as error:
            if stats['verdict'] == 'PASS':
                stats.update(verdict='FAIL', message=str(error))
        finally:
            if trace is not None:
                trace.close()
        high = max(high, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        stats.update(checker_time_s=round(time.monotonic() - started, 3),
                     peak_RSS_MiB=round(high / 1024, 3), max_rss_mib=max_rss_mib,
                     data_complete_correct=stats['verdict'] == 'PASS',
                     decoded_files_written=0)
        stats['throughput_MiB_s'] = round(stats['decoded_bytes'] / 2**20 / stats['checker_time_s'], 3)
        (output / 'stats.json').write_text(json.dumps(stats, indent=2))
        progress('finished', stats['events'])
        return stats


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--tc', type=int, required=True, choices=(260, 264))
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--manifest', type=Path)
    p.add_argument('--launch', action='store_true')
    p.add_argument('--max-rss-mib', type=int, default=768)
    p.add_argument('--binary', type=Path)
    p.add_argument('paths', type=Path, nargs='+')
    args = p.parse_args()
    os.environ['EP_CHECKER_MAX_RSS_MIB'] = str(args.max_rss_mib)
    args.output.mkdir(parents=True, exist_ok=True)
    os.environ['EP_CHECKER_SCRATCH_ROOT'] = str(args.output.resolve())
    memory_limit(args.max_rss_mib)
    try:
        stats = check(args.tc, args.paths, args.output, args.max_rss_mib,
                      json.loads(args.manifest.read_text()) if args.manifest else None,
                      args.launch, args.binary)
        print(json.dumps(stats), flush=True)
        if stats['verdict'] == 'ERROR(tooling)':
            print('ERROR(tooling): ' + stats['message'], flush=True)
            return 2
        print('>>> TC%d %s <<<' % (args.tc, 'PASSED' if stats['verdict'] == 'PASS' else 'FAILED'), flush=True)
        return 0 if stats['verdict'] == 'PASS' else 1
    except (ToolingError, OSError, MemoryError, EOFError, sqlite3.Error) as error:
        print('ERROR(tooling): %s; progress in %s' % (error, args.output), flush=True)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())
