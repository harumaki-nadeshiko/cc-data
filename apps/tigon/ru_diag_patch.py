"""Package the read-only observer changes as apply/revert patches."""
from pathlib import Path
import subprocess
assert Path('/.dockerenv').exists()
root=Path('/work');out=root/'build/tigon/existing-sharer-ru-20261113/diagnostic-observer-v1'
patch=(out/'diagnostic-observe.patch').read_text()
header=root/'apps/tigon/ru_capture_observer.hh'
diff=subprocess.run(['diff','-u','--label','/dev/null','--label','b/apps/tigon/ru_capture_observer.hh','/dev/null',str(header)],capture_output=True,text=True)
(out/'diagnostic-capture-apply.patch').write_text(diff.stdout+patch)
reverse=subprocess.run(['diff','-u','--label','a/apps/tigon/ru_capture_observer.hh','--label','/dev/null',str(header),'/dev/null'],capture_output=True,text=True).stdout
reverse+=subprocess.run(['diff','-u','--label','a/apps/phase3/Observe.hh','--label','b/apps/phase3/Observe.hh',str(out/'Observe.hh'),str(out/'Observe.hh.before')],capture_output=True,text=True).stdout
(out/'diagnostic-capture-revert.patch').write_text(reverse)
print('apply: patch -p1 < diagnostic-capture-apply.patch; revert: patch -p1 < diagnostic-capture-revert.patch')
