#!/usr/bin/env python3
"""Build the four real source combinations once, preserving B0 and original ELF."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import phase1_artifacts as frozen
from patch_combo_freeze import COMPONENTS

ROOT = frozen.ROOT
BASE = ROOT / 'logs/patch-combo-20261029'
BUILDS = {'C1': ('p1',), 'C12': ('p1', 'p2'), 'C3': ('p3',),
          'C123': ('p1', 'p2', 'p3')}

def main():
    assert Path('/.dockerenv').exists()
    changed = sorted({p for names in COMPONENTS.values() for p in names})
    patched = {p: (ROOT / p).read_bytes() if (ROOT / p).exists() else None for p in changed}
    baseline = {p: (BASE / 'inputs' / p).read_bytes()
                if (BASE / 'inputs' / p).exists() else None for p in changed}
    for name in ('patched', 'artifacts'):
        (BASE / name).mkdir(exist_ok=True)
    for p, data in patched.items():
        if data is not None:
            dest = BASE / 'patched' / p
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
    binary = ROOT / 'build/ARM/gem5.opt'
    old = BASE / 'artifacts/B0.gem5.opt'
    if not old.exists():
        shutil.copy2(binary, old)
    old_ubio=BASE / 'artifacts/B0.ubio'
    if not old_ubio.exists(): shutil.copy2(ROOT/'build/bin/ubio',old_ubio)
    receipt_path=BASE / 'builds.json'
    receipts = json.loads(receipt_path.read_text()) if receipt_path.exists() else {}
    receipts['B0'] = dict(sha256=frozen.sha256(old), ubio_sha256=frozen.sha256(old_ubio), reused=True)
    frozen.write_json(BASE / 'builds.json', receipts)
    env = dict(os.environ, CCACHE_DIR=str(ROOT / 'build/ccache'))
    try:
        for combo, patches in BUILDS.items():
            selected = {p for patch in patches for p in COMPONENTS[patch]}
            for p in changed:
                data = patched[p] if p in selected else baseline[p]
                path = ROOT / p
                if data is None:
                    if path.exists(): path.unlink()
                elif not path.exists() or path.read_bytes() != data:
                    path.write_bytes(data)
            started = time.time()
            snapshot = frozen.source_snapshot()
            selected_hashes={p:frozen.sha256(ROOT/p) for p in selected if (ROOT/p).exists()}
            if receipts.get(combo,{}).get('selected_hashes') == selected_hashes:
                print(combo, 'UNCHANGED', flush=True)
                continue
            # Older receipts predate the targeted selected-file fingerprint.
            old_files=receipts.get(combo,{}).get('source',{}).get('files',{})
            if old_files and all(old_files.get(p)==sha for p,sha in selected_hashes.items()):
                receipts[combo]['selected_hashes']=selected_hashes
                print(combo, 'UNCHANGED', flush=True)
                continue
            with (BASE / (combo + '.build.log')).open('w') as stream:
                native=BASE/'artifacts/p1.ubio'
                native_source=frozen.sha256(ROOT/'modules/ubiomodule/ubio_main.cc')
                native_receipt=BASE/'native.json'
                if 'p1' in patches and (not native_receipt.exists() or
                        json.loads(native_receipt.read_text())['source_sha256']!=native_source):
                    subprocess.run(['bash','scripts/build_ubio.sh'],cwd=ROOT,env=env,
                                   stdout=stream,stderr=subprocess.STDOUT,check=True)
                    shutil.copy2(ROOT/'build/bin/ubio',native)
                    frozen.write_json(native_receipt,dict(source_sha256=native_source,
                                      sha256=frozen.sha256(native)))
                code = subprocess.call(['scons', '-C', 'gem5', str(binary), '-j24'],
                                       cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT)
            receipt = dict(status='PASS' if code == 0 else 'FAIL', exit_code=code,
                           started=started, elapsed_sec=time.time()-started,
                           patches=patches, source=snapshot)
            receipt['selected_hashes']=selected_hashes
            if code == 0:
                dest = BASE / 'artifacts' / (combo + '.gem5.opt')
                shutil.copy2(binary, dest)
                receipt['sha256'] = frozen.sha256(dest)
                receipt['ubio_sha256']=frozen.sha256(native if 'p1' in patches else old_ubio)
            receipts[combo] = receipt
            frozen.write_json(BASE / 'builds.json', receipts)
            print(combo, receipt['status'], receipt['elapsed_sec'], receipt.get('sha256'), flush=True)
            if code: return code
    finally:
        for p, data in patched.items():
            if data is not None: (ROOT / p).write_bytes(data)
            elif (ROOT / p).exists(): (ROOT / p).unlink()
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
