from pathlib import Path
import hashlib,json,shutil
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]/'build/tigon'
src=root/'sim-2n-1794285565098579331'
dst=root/'stability-study/protected-pass-1794285565098579331'
dst.mkdir(exist_ok=True)
manifest={}
for pattern in ('result.json','environment.json','topo.json','gem5-*.log','node*/guest.*','node*/drain.json','node*/stats.txt'):
    for f in src.glob(pattern):
        target=dst/f.relative_to(src);target.parent.mkdir(parents=True,exist_ok=True)
        shutil.copy2(f,target)
        manifest[str(f.relative_to(src))]=hashlib.sha256(f.read_bytes()).hexdigest()
(dst/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n')
interrupted=root/'sim-2n-1794286904986842941'
(interrupted/'interrupted.json').write_text(json.dumps(dict(passed=False,
    reason='ENOSPC in pump and finally ps; no completed receipt; orphan exact PIDs enumerated and killed',
    pids=[42116,42122,42124,42130,42136],last_observed_tick_approx=5180000000),indent=2)+'\n')
print(dst)
