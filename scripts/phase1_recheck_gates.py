#!/usr/bin/env python3
"""Recheck Python/model gates after a successful binary build; never compile.

Only checker/model Python changes may reuse an epoch. Every compiled input,
configuration, ELF and native binary must still match the original build receipt.
The original failed receipt and logs remain immutable audit evidence.
"""
import copy
import json
from pathlib import Path
import sys
import time

import phase1_artifacts as frozen
from phase1_build_epoch import Epoch, TESTS


def checker_input(name):
    return (name.endswith('.py') and name.startswith(('scripts/', 'tests/e2e/'))) or name == 'tests/e2e/run_multi.sh'


def main():
    if not Path('/.dockerenv').is_file():
        raise SystemExit('Docker ubcc-dev:ubuntu20.04 required')
    started = time.time()
    previous = json.loads((frozen.ROOT / 'build/m1/epoch.json').read_text())
    required = set(frozen.REQUIRED_GATES) - {'model'} - {'test_' + n for n in TESTS}
    required.discard('test_phase1_scope_reference')
    if any(previous['gates'].get(n, {}).get('status') != 'PASS' for n in required):
        raise SystemExit('cannot recheck: a binary/native/reference build gate failed')
    current = frozen.source_snapshot()
    old = previous['source']['files']
    changed = sorted(n for n in set(old) | set(current['files'])
                     if old.get(n) != current['files'].get(n))
    if any(not checker_input(n) for n in changed):
        raise SystemExit('compiled/configuration inputs changed; rebuild required: ' + str(changed))
    for name, digest in previous['artifacts'].items():
        if name.startswith('build/m1/litmus/') or name == 'build/m1/model-receipt.json':
            continue  # replaced only by the independently executed model gate
        path = frozen.ROOT / name
        if not path.is_file() or frozen.sha256(path) != digest:
            raise SystemExit('original build artifact changed: ' + name)
    logs = frozen.ROOT / ('build/m1/recheck-' + time.strftime('%Y%m%d-%H%M%S'))
    logs.mkdir()
    frozen.write_json(logs / 'original-epoch.json', previous)
    epoch = Epoch(logs)
    epoch.gates = copy.deepcopy(previous['gates'])
    epoch.model(None)
    for name in TESTS + ('phase1_scope_reference',):
        directory = 'scripts' if name == 'phase1_scope_reference' else 'tests/e2e'
        epoch.run('test_' + name, [sys.executable, '-m', 'unittest', 'discover',
                  '-s', directory, '-p', 'test_' + name + '.py', '-v'])
    metadata = dict(previous['metadata'], verification_only=True,
                    binary_build_epoch_sha256=previous['epoch_sha256'],
                    original_receipt=str((logs / 'original-epoch.json').relative_to(frozen.ROOT)),
                    checker_changes=changed, logs=str(logs.relative_to(frozen.ROOT)),
                    original_build_source_unchanged=previous['gates']['source_unchanged'])
    result = frozen.seal_epoch(epoch.gates, started, time.time(), metadata, initial_source=current)
    frozen.write_json(logs / 'epoch.json', result)
    print('Verification-only epoch: ' + result['status'], flush=True)
    return 0 if result['status'] == 'PASS' else 1


if __name__ == '__main__':
    sys.exit(main())
