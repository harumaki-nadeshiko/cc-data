from pathlib import Path
import hashlib,json,shutil,subprocess
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
out=root/'build/tigon/stability-study'
src=root/'build/tigon/isolated/gem5/build/ARM/gem5.fast'
dst=out/'gem5.fast'
assert not dst.exists()
shutil.copy2(src,dst)
digest=lambda p:hashlib.sha256(p.read_bytes()).hexdigest()
receipt=dict(sha256=digest(dst),source_sha256=digest(src),
    command='FRAMEWORK_BACKEND_LIB=/work/build/framework/lib/libframework_local.a scons build/ARM/gem5.fast --ignore-style -j4',
    container_cpus=subprocess.check_output(['bash','-lc','taskset -pc $$'],text=True))
(out/'fast.json').write_text(json.dumps(receipt,indent=2)+'\n')
print(json.dumps(receipt,indent=2))
