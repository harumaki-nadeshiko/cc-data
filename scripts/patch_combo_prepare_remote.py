#!/usr/bin/env python3
"""Materialize isolated runtime roots, without rebuilding or touching old runs."""
import argparse
import json
from pathlib import Path
import shutil
import sys

def main():
    assert Path('/.dockerenv').exists()
    parser=argparse.ArgumentParser()
    parser.add_argument('--base', type=Path, required=True)
    parser.add_argument('--campaign', type=Path, required=True)
    args=parser.parse_args()
    sys.path.insert(0, str(args.base / 'scripts'))
    sys.path.insert(0, str(args.campaign / 'control'))
    from patch_combo_freeze import COMPONENTS
    from run_patch_combo_campaign import ORDER, PATCHES, BUILD
    roots=args.campaign / 'roots'
    roots.mkdir(exist_ok=True)
    inputs=args.campaign / 'inputs'
    patched=args.campaign / 'patched'
    names={p for group in COMPONENTS.values() for p in group}
    for combo in ORDER:
        root=roots / combo
        if root.exists(): raise ValueError('root already exists: '+str(root))
        root.mkdir()
        # Runtime configuration and the source receipt remain independent.
        for dirname in ('scripts','tests','config','configs','protocol','modules','framework','gem5','thirdparty'):
            source=args.base / dirname
            if source.exists():
                shutil.copytree(source, root / dirname, symlinks=True,
                    ignore=shutil.ignore_patterns('build','logs','__pycache__','.git',
                        'shared_ipc','m5out','tmp','.sconsign*'))
        for p in names:
            source=(patched if any(p in COMPONENTS[patch] for patch in PATCHES[combo]) else inputs) / p
            dest=root / p
            if source.exists():
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, dest)
            elif dest.exists(): dest.unlink()
        # Campaign control code is not a semantic patch.
        shutil.copy2(args.campaign / 'control/run_patch_combo_campaign.py',
                     root / 'scripts/run_patch_combo_campaign.py')
        build=root / 'build'
        (build / 'ARM').mkdir(parents=True)
        (build / 'm1').mkdir()
        (build / 'ARM/gem5.opt').symlink_to(args.campaign / 'artifacts' / (BUILD[combo]+'.gem5.opt'))
        (build/'framework').symlink_to(args.base/'build/framework')
        (build/'bin').mkdir()
        for name in ('networksim','barrier_manager'):
            (build/'bin'/name).symlink_to(args.base/'build/bin'/name)
        (build/'bin/ubio').symlink_to(args.campaign/'artifacts'/
            ('p1.ubio' if 'p1' in PATCHES[combo] else 'B0.ubio'))
        for name in ('workloads','litmus','model-receipt.json'):
            source=args.base / 'build/m1' / name
            if source.exists(): (build / 'm1' / name).symlink_to(source)
        print('READY', combo, flush=True)
    shutil.copy2(args.base / 'logs/pristine-o3-ubcc-v2/results.json', args.campaign / 'historical-results.json')
    return 0

if __name__=='__main__': raise SystemExit(main())
