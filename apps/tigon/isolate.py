"""Create a private COW snapshot of the existing P3 build, no shared writes."""
from pathlib import Path
import subprocess
import shutil
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
work=root/'build/tigon/isolated'
work.mkdir(exist_ok=False)
source=root/'apps/phase3/transparent/work/gem5'
subprocess.run(['cp','-a','--reflink=auto',str(source),str(work/'gem5')],check=True)
for name in ('apps','protocol','framework','modules','thirdparty','configs'):
    (work/name).symlink_to(root/name,target_is_directory=True)
(work/'build').mkdir()
print(work)
