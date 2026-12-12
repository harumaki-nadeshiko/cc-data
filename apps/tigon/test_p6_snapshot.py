from pathlib import Path
import subprocess,json,os,time
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2];out=root/'build/tigon'/('a-snapshot-test-'+str(time.time_ns()));out.mkdir()
subprocess.run(['g++','-std=c++17','-I'+str(root),str(root/'tools/p6_snapshot_test.cc'),'-o',str(out/'test')],check=True)
subprocess.run([str(out/'test')],env=dict(os.environ,P6_SNAPSHOT_DIR=str(out)),check=True)
p=out/'snapshot-test-2-1-barrier.jsonl';rows=[json.loads(l) for l in p.read_text().splitlines()]
assert rows[-2]==dict(collection='bounded',total=10000,emitted=256,truncated=9744)
assert rows[-1]==dict(collection='empty',total=0,emitted=0,truncated=0)
assert len(rows)==258 and p.stat().st_size<10000
(out/'result.json').write_text(json.dumps(dict(status='PASS',rows=len(rows),bytes=p.stat().st_size)))
print(out)
