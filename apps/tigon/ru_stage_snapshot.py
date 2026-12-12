"""Track this task's stages relative to the dirty starting tree, not HEAD."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

ROOT=Path(__file__).resolve().parents[2]
OUT=ROOT/'build/tigon/existing-sharer-ru-20261113'
EP='build/tigon/isolated/gem5/src/mem/ruby/protocol/chi/ep/'
FILES=['modules/ubiomodule/UBCCController.cc','modules/ubiomodule/UBCCController.hh',
       'modules/ubiomodule/ubio_main.cc','modules/ubiomodule/ubio_types.hh',
       'protocol/CoherenceMessage.hh','protocol/RURecovery.hh',
       'tools/ru_combine_test.cc','tools/ru_recovery_test.cc',
       'apps/tigon/ru_line.cc',
       'apps/tigon/ru_stage_snapshot.py','apps/tigon/build_ru_candidate.py',
       'apps/tigon/ru_inspect.py','apps/tigon/ru_campaign.py',
       'apps/tigon/ru_fault_matrix.py','apps/tigon/ru_matrix_watch.py',
       'apps/tigon/ru_stage_status.py',
       'apps/tigon/ru_gated_campaign.py',
       'apps/tigon/ru_diff_totals.py',
       'tools/coherence_message_abi_test.cc','modules/ubiomodule/UpgradeWire.hh',
       'build/tigon/isolated/gem5/src/mem/ruby/protocol/chi/CHI-cache.sm',
       'build/tigon/isolated/gem5/src/mem/ruby/protocol/chi/CHI-cache-actions.sm',
       'gem5/src/mem/ruby/protocol/chi/ep/CoherenceMessage.hh',
       'scripts/run_ru_combine_test.sh','apps/tigon/run_sim.py','apps/tigon/sim_config.py',
       'gem5/configs/ruby/CHI_ubcc_framework.py',
       'build/tigon/isolated/gem5/configs/ruby/CHI_ubcc_framework.py',
       'build/tigon/isolated/gem5/src/mem/ruby/system/Sequencer.cc']
FILES += [EP+x for x in ('CoherenceMessage.hh','EPBackend.cc','EPBackend.hh',
                         'UBAdapter.cc','UBAdapter.hh','EPSNFController.cc',
                         'EPRNFController.cc','EPBackend.py','M9SelfTest.cc')]

p=argparse.ArgumentParser();p.add_argument('stage');p.add_argument('--previous',default='baseline')
p.add_argument('--extend',action='store_true')
a=p.parse_args();dest=OUT/a.stage;dest.mkdir(parents=True,exist_ok=a.extend)
manifest=json.loads((dest/'manifest.json').read_text()) if a.extend and (dest/'manifest.json').exists() else {}
for name in FILES:
    src=ROOT/name;dst=dest/name;dst.parent.mkdir(parents=True,exist_ok=True)
    if a.extend and dst.exists():
        manifest.setdefault(name,dict(existed=src.exists(),sha256=hashlib.sha256(dst.read_bytes()).hexdigest()))
        continue
    if src.exists(): shutil.copy2(src,dst)
    else: dst.write_bytes(b'')
    manifest[name]=dict(existed=src.exists(),sha256=hashlib.sha256(dst.read_bytes()).hexdigest())
(dest/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
if a.stage=='baseline':
    if not (dest/'git-status.txt').exists():
        (dest/'git-status.txt').write_text(subprocess.check_output(['git','status','--short'],cwd=ROOT,text=True))
else:
    rows=[];patch=[]
    for name in FILES:
        before=OUT/a.previous/name;after=dest/name
        if not before.exists():
            before.parent.mkdir(parents=True,exist_ok=True)
            original=OUT/'baseline'/name
            before.write_bytes(original.read_bytes() if original.exists() else b'')
        d=subprocess.run(['git','diff','--no-index','--numstat',str(before),str(after)],text=True,capture_output=True)
        if d.stdout:
            plus,minus,_=d.stdout.split('\t',2)
            rows.append(dict(file=name,added=int(plus),deleted=int(minus)))
            patch.append(subprocess.run(['git','diff','--no-index',str(before),str(after)],text=True,capture_output=True).stdout)
    (dest/'diffstat.json').write_text(json.dumps(dict(stage=a.stage,previous=a.previous,files=rows,
        added=sum(r['added'] for r in rows),deleted=sum(r['deleted'] for r in rows)),indent=2)+'\n')
    (dest/'stage.patch').write_text(''.join(patch))
    print((dest/'diffstat.json').read_text())
