#!/usr/bin/env python3
"""Compatibility entry point for the single official pinned herd gate.

Run inside ubcc-dev:ubuntu20.04. The actual gate/bootstrap/evidence implementation
is scripts/phase1_herd_gate.{sh,py}; all generated artifacts live in build/m1.
This module's parser adapter is also used by checker injected tests.
"""
import importlib.util
import os
import pathlib
import sys


def official_gate():
    path = pathlib.Path(__file__).resolve().parents[3] / 'scripts/phase1_herd_gate.py'
    spec = importlib.util.spec_from_file_location('_phase1_official_herd', path)
    gate = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gate)
    return gate


def enumerate_states(output, registers):
    gate = official_gate()
    try:
        return set(map(tuple, gate.enumerate_states(output, registers)))
    except gate.GateError as error:
        raise ValueError(str(error)) from error


def main():
    if not pathlib.Path('/.dockerenv').is_file():
        raise SystemExit('model execution is Docker-only (ubcc-dev:ubuntu20.04)')
    script = pathlib.Path(__file__).resolve().parents[3] / 'scripts/phase1_herd_gate.sh'
    os.execv('/bin/bash', ['bash', str(script)] + sys.argv[1:])


if __name__ == '__main__':
    main()
