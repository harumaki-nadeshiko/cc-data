#!/usr/bin/env python3
"""Freeze pre-patch inputs before editing; invoke in Docker only."""
import json
from pathlib import Path
import shutil
import time
import phase1_artifacts as frozen

COMPONENTS = {
    'p1': ['gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc',
           'modules/ubiomodule/ubio_main.cc'],
    'p2': ['gem5/src/mem/ruby/system/Sequencer.cc',
           'gem5/src/mem/ruby/system/Sequencer.hh',
           'gem5/src/arch/arm/isa.cc', 'gem5/src/arch/arm/faults.cc',
           'gem5/src/arch/arm/isa/insts/misc64.isa',
           'gem5/src/arch/arm/isa/insts/misc.isa',
           'gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm',
           'gem5/src/mem/ruby/protocol/RubySlicc_Types.sm',
           'gem5/src/mem/ruby/system/LocalReservation.hh',
           'tools/se_contract_reference_test.cc'],
    'p3': ['gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc',
           'tests/e2e/protocol_watchdog.py'],
    'p4': ['scripts/run_se_atomic_matrix.py', 'tests/e2e/run_multi.sh',
           'tests/e2e/se_primitives_verify.py'],
}

if __name__ == '__main__':
    assert Path('/.dockerenv').exists(), 'Docker required'
    target = frozen.ROOT / 'logs/patch-combo-20261029/inputs'
    target.mkdir(parents=True, exist_ok=False)
    for names in COMPONENTS.values():
        for name in names:
            path = frozen.ROOT / name
            if path.exists():
                dest = target / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, dest)
    frozen.write_json(target / 'freeze.json', dict(started=time.time(), components=COMPONENTS,
                      source=frozen.source_snapshot()))
    print(target, flush=True)
