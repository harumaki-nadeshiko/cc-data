#!/usr/bin/env python3
"""Lossless bounded frames; raw files are startup/error locators, not evidence."""
import argparse
import os
from pathlib import Path
import sys
import time
import zlib
import select


def main():
    p = argparse.ArgumentParser()
    p.add_argument('path', type=Path)
    args = p.parse_args()
    if not Path('/.dockerenv').exists(): p.error('Docker required')
    compressed = args.path.with_name(args.path.name + '.oev.gz')
    encoder = zlib.compressobj(1, zlib.DEFLATED, 31)
    with args.path.open('wb', buffering=0) as raw, compressed.open('wb', buffering=0) as evidence:
        initial, pending = 0, b''
        frame, flushed = 0, time.monotonic()
        while True:
            ready, _, _ = select.select([sys.stdin.fileno()], [], [], .25)
            if not ready:
                if frame:
                    evidence.write(encoder.flush(zlib.Z_SYNC_FLUSH))
                    frame, flushed = 0, time.monotonic()
                continue
            block = os.read(sys.stdin.fileno(), 64 * 1024)
            if not block: break
            evidence.write(encoder.compress(block))
            frame += len(block)
            if frame >= 64 * 1024 or time.monotonic() - flushed >= .25:
                evidence.write(encoder.flush(zlib.Z_SYNC_FLUSH))
                frame, flushed = 0, time.monotonic()
            pending += block
            lines = pending.split(b'\n')
            pending = lines.pop()
            if len(pending) > 4 * 2**20:
                # All bytes already live in the evidence stream.
                pending = pending[-4096:]
            for line in lines:
                # No protocol marker duplicates: consumers see each event once.
                if (b'STEP5' in line or b'run loop' in line or b'Run loop' in line or
                    b'FATAL' in line or b'fatal:' in line or b'panic:' in line or
                    b'Entering event loop' in line or b'READY' in line):
                    raw.write(line + b'\n')
                elif b'[PEER-EXIT-' in line or b'[NETWORK-EXIT-' in line:
                    raw.write(line + b'\n')
        evidence.write(encoder.flush(zlib.Z_FINISH))
    return 0


if __name__ == '__main__': raise SystemExit(main())
