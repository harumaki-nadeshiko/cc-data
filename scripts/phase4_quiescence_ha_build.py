#!/usr/bin/env python3
"""Docker-only: extend private P4 read-only Home receipts to the HA backend."""
import difflib
import hashlib
import json
from pathlib import Path
import subprocess


def main():
    assert Path('/.dockerenv').exists()
    root=Path('/work'); source=root/'modules/ubiomodule/ubio_main.cc'
    out=root/'quiescence-ha-build';out.mkdir(exist_ok=False)
    before=source.read_text()
    old='std::string snapshot = ubcc ? ubcc->responsibilitySnapshot(false) : "";'
    assert before.count(old)==1
    text=before.replace(old,'''std::string snapshot = ubcc ? ubcc->responsibilitySnapshot(false) :
                    haController ? haController->responsibilitySnapshot(nid,sid,false) : "";''')
    old='                values["tick"] = tick;'
    assert text.count(old)==1
    text=text.replace(old,'''                values["tick"] = tick;
                values["home_kind"] = haController ? 1 : 0;
                if (haHost && haAdapter) {
                    values["pending_data_requests"] = haHost->dsmData.pendingCount;
                    values["pending_ha_requests"] = haAdapter->requests.size();
                    values["pending_ha_outputs"] = haAdapter->pendingHAOutputs.size();
                }''')
    source.write_text(text)
    (out/'ubio_main.cc.before').write_text(before)
    (out/'ubio_main.cc.patch').write_text(''.join(difflib.unified_diff(before.splitlines(True),text.splitlines(True),
        fromfile='before/ubio_main.cc',tofile='after/ubio_main.cc')))
    cmd=json.loads((root/'quiescence-build/binaries.json').read_text())['commands']['ubio']
    cmd[cmd.index('-o')+1]=str(out/'ubio-quiescence-all')
    with (out/'build.log').open('w') as f:
        result=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT)
    if result.returncode:raise SystemExit(result.returncode)
    receipt=dict(scope='read-only Home observation; no protocol/drop/admission/lifecycle change',
        command=cmd,sha256={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (source,out/'ubio-quiescence-all')})
    (out/'build.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(json.dumps(receipt,indent=2))


if __name__=='__main__':main()
