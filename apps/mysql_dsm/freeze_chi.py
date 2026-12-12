#!/usr/bin/env python3
import hashlib
import json
from pathlib import Path
import shutil
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2];out=root/'build/mysql_dsm'
source=out/'se-work/gem5/build/ARM/gem5.fast'
target=out/'gem5-chi.fast';shutil.copy2(source,target)
result=dict(binary=str(target),sha256=hashlib.sha256(target.read_bytes()).hexdigest(),
            ruby_set_bits=256,source=str(source),build_log=str(out/'chi-gem5-build.log'),
            semantic_patch='apps/mysql_dsm/se-page-owner.patch',cpu_pipeline_changes=False)
patch=out/'order-evidence.patch'
if patch.exists():result['evidence_patch_sha256']=hashlib.sha256(patch.read_bytes()).hexdigest()
(out/'chi-gem5-build.json').write_text(json.dumps(result,indent=2)+'\n');print(json.dumps(result,indent=2))
