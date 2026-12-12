"""Losslessly archive only this task's completed large traces, with hashes."""
from pathlib import Path
import gzip,hashlib,json
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]/'build/tigon'
records=[]
for run in ('sim-2n-1794272232455754068','sim-2n-1794277120543369715'):
    for src in (root/run).glob('node*/trace.log'):
        dst=src.with_suffix('.log.gz')
        if dst.exists():continue
        sha=hashlib.sha256();n=0
        with src.open('rb') as reader,gzip.open(dst,'wb',compresslevel=1) as writer:
            while True:
                block=reader.read(8<<20)
                if not block:break
                sha.update(block);n+=len(block);writer.write(block)
        verify=hashlib.sha256()
        with gzip.open(dst,'rb') as reader:
            while True:
                block=reader.read(8<<20)
                if not block:break
                verify.update(block)
        assert verify.digest()==sha.digest()
        records.append(dict(source=str(src),archive=str(dst),bytes=n,sha256=sha.hexdigest(),compressed_bytes=dst.stat().st_size))
        src.unlink()
        print(records[-1],flush=True)
(root/'stability-study/trace-archives.json').write_text(json.dumps(records,indent=2)+'\n')
