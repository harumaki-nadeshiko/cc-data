#!/usr/bin/env python3
"""Finish the isolated diagnostic build; output-only UBIO trace and receipt."""
import difflib
import hashlib
import json
from pathlib import Path
import shutil
import subprocess


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    assert Path('/.dockerenv').exists(), 'Docker required'
    root = Path('/work')
    out = root / 'node5-evidence'
    source = root / 'modules/ubiomodule/ubio_main.cc'
    text = source.read_text()
    anchor = '            const bool homeRecovery = coh->h.type == CoherenceMessageType::OuterFenceReq ||'
    assert text.count(anchor) == 1
    addition = '''            if (tick >= 4000000000ULL && ((coh->h.type == CoherenceMessageType::WritebackReq && coh->h.srcNode == 5) ||
                    (coh->h.type == CoherenceMessageType::WritebackResp && coh->h.dstNode == 5))) {
                static unsigned printed = 0;
                if (printed++ < 10000)
                    LogInfo("UBIO", "[P4-NODE5-WIRE] stage={} local={}:{} tick={} wire={} type={} reqId={} src={}:{} dst={}:{} home={}:{} pa=0x{:x} gem5Done={}",
                        fromNetwork ? "UBIO_RECV_NET" : "UBIO_RECV_GEM5", nid, sid, tick, GetMessageTimestamp(m),
                        coherenceMsgTypeName(coh->h.type), coh->h.reqId, coh->h.srcNode, coh->h.srcSocket,
                        coh->h.dstNode, coh->h.dstSocket, coh->h.homeNode, coh->h.homeSocket, coh->h.homeLinePa, gem5Done);
            }

'''
    if 'stage={} local={}:{} tick={} wire={}' not in text:
        source.write_text(text.replace(anchor, addition + anchor))
    sources = [root / 'modules/ubiomodule' / (s + '.cc') for s in (
        'ubio_main','UBCCController','ResidentDir','BackstoreSchemaA','BackstoreSchemaC',
        'BackstoreSchemaH64','BackstoreHostH64','NodeAddressMap','PeerExitCoordinator')]
    sources += [root/'modules/hamodule/FlatBitmapDirectory.cc',root/'modules/hamodule/HAController.cc']
    cmd = ['g++','-std=c++17','-O2','-Wall','-pthread','-I/work/modules/ubiomodule',
        '-I/work/modules/ubiomodule/mem/ruby','-I/work/build/framework/include','-I/work',
        '-I/work/thirdparty/zeromq/include']+list(map(str,sources))+[
        '/work/build/framework/lib/libframework_local.a','-L/work/thirdparty/zeromq/lib',
        '-lzmq','-lpthread','-o',str(out/'ubio-diag')]
    with (out/'ubio-build.log').open('w') as log:
        r = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT)
    if r.returncode: raise SystemExit(r.returncode)
    tree = root/'build/tigon/isolated/gem5'
    shutil.copy2(tree/'build/ARM/gem5.fast',out/'gem5-node5-diag.fast')
    for name, after in [('UBAdapter.cc',tree/'src/mem/ruby/protocol/chi/ep/UBAdapter.cc'),('ubio_main.cc',source)]:
        before = out/(name+'.before')
        (out/(name+'.patch')).write_text(''.join(difflib.unified_diff(before.read_text().splitlines(True),
            after.read_text().splitlines(True),fromfile='before/'+name,tofile='after/'+name)))
        shutil.copy2(after,out/name)
    receipt=dict(scope='only diagnostic inform/LogInfo statements; no transitions, protocol or O3 changes',
        command=cmd, sha256={str(p.relative_to(root)):sha(p) for p in (out/'ubio-diag',out/'gem5-node5-diag.fast',
        source,tree/'src/mem/ruby/protocol/chi/ep/UBAdapter.cc')},
        compiler=subprocess.check_output(['g++','--version'],text=True))
    (out/'final-build.json').write_text(json.dumps(receipt,indent=2)+'\n')
    print(json.dumps(receipt,indent=2))


if __name__ == '__main__':
    main()
