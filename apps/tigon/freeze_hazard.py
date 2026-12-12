from pathlib import Path
import hashlib,json,shutil,difflib
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
out=root/'build/tigon/stability-study'
tree=root/'build/tigon/isolated/gem5'
manifest={}
for name in ('gem5.fast','gem5.opt'):
    dst=out/name.replace('gem5.','gem5-hazard.')
    assert not dst.exists()
    shutil.copy2(tree/'build/ARM'/name,dst)
    manifest[dst.name]=hashlib.sha256(dst.read_bytes()).hexdigest()
rel='src/mem/ruby/protocol/chi/CHI-cache-ports.sm'
before=(root/'apps/phase3/transparent/work/gem5'/rel).read_text().splitlines(True)
after=(tree/rel).read_text().splitlines(True)
(out/'hazard-routing.patch').write_text(''.join(difflib.unified_diff(before,after,fromfile='a/'+rel,tofile='b/'+rel)))
(out/'hazard-inputs.json').write_text(json.dumps(manifest,indent=2)+'\n')
print(manifest)
