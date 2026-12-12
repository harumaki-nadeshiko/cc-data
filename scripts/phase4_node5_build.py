#!/usr/bin/env python3
"""Docker-only diagnostics in the separately copied P4 tree; no state-machine edits."""
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/work')
TREE = ROOT / 'build/tigon/isolated/gem5'
OUT = ROOT / 'node5-evidence'


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def edit(path, old, new):
    text = path.read_text()
    assert text.count(old) == 1, (path, old)
    path.write_text(text.replace(old, new))


def main():
    assert Path('/.dockerenv').exists(), 'Docker required'
    OUT.mkdir(exist_ok=True)
    adapter = TREE / 'src/mem/ruby/protocol/chi/ep/UBAdapter.cc'
    ubio = ROOT / 'modules/ubiomodule/ubio_main.cc'
    before = {str(p): sha(p) for p in (adapter, ubio)}
    edit(adapter, '    if (final) {\n        for (const auto &r : _readyResponses)', '''    if (final) {
        inform("[P4-NODE5-BREAKDOWN] node=%d socket=%d tick=%lu atomics=%lu ordinary=%lu ready=%lu reads=%lu writebacks=%lu ha_permissions=%lu pendingByReqId=%lu backend_outer=%lu exitResponsibilities=%lu\\n",
            _nodeId, _socketId, curTick(), _pendingAtomics.size(), _ordinaryRetries.size(),
            _readyResponses.size(), _inflightReadReqs.size(), _inflightWritebackReqs.size(),
            _inflightHAPermissionReqs.size(), _pendingByReqId.size(),
            _backend ? _backend->outerPendingRequests() : 0, exitResponsibilities());
        for (const auto &r : _ordinaryRetries) {
            const auto &m = r.second.request;
            inform("[P4-NODE5-PENDING] node=%d set=ordinary type=%s reqId=%lu home=%u:%u pa=0x%lx epoch=%lu enqueue=%lu retry=%lu kind=%u\\n",
                _nodeId, coherenceMsgTypeName(m.h.type), m.h.reqId, m.h.homeNode, m.h.homeSocket,
                m.h.homeLinePa, m.h.epoch, m.h.enqueueTick, r.second.retry,
                m.h.type == CoherenceMessageType::WritebackReq ? unsigned(m.b.writebackReq.kind) : 0);
        }
        for (auto id : _inflightWritebackReqs)
            inform("[P4-NODE5-PENDING] node=%d set=writeback type=WritebackReq reqId=%lu\\n", _nodeId, id);
        for (const auto &r : _inflightReadReqs)
            inform("[P4-NODE5-PENDING] node=%d set=read type=ReadReq reqId=%lu retry=%lu\\n", _nodeId, r.first, r.second);
        for (auto id : _inflightHAPermissionReqs)
            inform("[P4-NODE5-PENDING] node=%d set=ha_permission type=HAPermissionReq reqId=%lu\\n", _nodeId, id);
        for (const auto &r : _pendingAtomics)
            inform("[P4-NODE5-PENDING] node=%d set=atomic type=%s reqId=%lu home=%u:%u pa=0x%lx\\n",
                _nodeId, coherenceMsgTypeName(r.second.request.h.type), r.second.request.h.reqId,
                r.second.request.h.homeNode, r.second.request.h.homeSocket, r.second.request.h.homeLinePa);
        for (const auto &r : _pendingByReqId)
            inform("[P4-NODE5-PENDING] node=%d set=pendingByReqId type=%s response=%s reqId=%lu home=%d pa=0x%lx epoch=%lu\\n",
                _nodeId, coherenceMsgTypeName(r.second.reqType), coherenceMsgTypeName(r.second.respType),
                r.second.reqId, r.second.homeNode, r.second.homeLinePa, r.second.epoch);
        for (const auto &r : _readyResponses)''')
    edit(adapter, '        static int _tscount = 0;', '''        if (_nodeId == 5 && msg.h.type == CoherenceMessageType::WritebackReq && curTick() >= 4000000000ULL) {
            static unsigned printed = 0;
            if (printed++ < 5000)
                inform("[P4-NODE5-WIRE] stage=GEM5_SEND node=%d tick=%lu wire=%lu type=%s reqId=%lu home=%u:%u dst=%u:%u pa=0x%lx epoch=%lu kind=%u\\n",
                    _nodeId, curTick(), sendTs, coherenceMsgTypeName(msg.h.type), msg.h.reqId,
                    msg.h.homeNode, msg.h.homeSocket, msg.h.dstNode, msg.h.dstSocket,
                    msg.h.homeLinePa, msg.h.epoch, unsigned(msg.b.writebackReq.kind));
        }
        static int _tscount = 0;''')
    edit(adapter, '    const PendingKey incoming{coh->h.type, coh->h.reqId};', '''    if (_nodeId == 5 && coh->h.type == CoherenceMessageType::WritebackResp && curTick() >= 4000000000ULL) {
        static unsigned printed = 0;
        if (printed++ < 5000)
            inform("[P4-NODE5-WIRE] stage=GEM5_RECV node=%d tick=%lu type=%s reqId=%lu src=%u:%u pa=0x%lx epoch=%lu success=%d\\n",
                _nodeId, curTick(), coherenceMsgTypeName(coh->h.type), coh->h.reqId,
                coh->h.srcNode, coh->h.srcSocket, coh->h.homeLinePa, coh->h.epoch,
                coh->b.writebackResp.success);
    }
    const PendingKey incoming{coh->h.type, coh->h.reqId};''')
    edit(ubio, '    bool ok = SendMessage(port, buf);', '''    bool ok = SendMessage(port, buf);
    if (tick >= 4000000000ULL && ((msg.h.type == CoherenceMessageType::WritebackReq && msg.h.srcNode == 5) ||
            (msg.h.type == CoherenceMessageType::WritebackResp && msg.h.dstNode == 5))) {
        static unsigned printed = 0;
        if (printed++ < 10000)
            LogInfo("UBIO", "[P4-NODE5-WIRE] stage={} tick={} wire={} type={} reqId={} src={}:{} dst={}:{} home={}:{} pa=0x{:x} ok={}",
                toNetwork ? "UBIO_SEND_NET" : "UBIO_SEND_GEM5", tick, sendTs,
                coherenceMsgTypeName(msg.h.type), msg.h.reqId, msg.h.srcNode, msg.h.srcSocket,
                msg.h.dstNode, msg.h.dstSocket, msg.h.homeNode, msg.h.homeSocket, msg.h.homeLinePa, ok);
    }''')
    receipt = dict(before=before, after={str(p): sha(p) for p in (adapter, ubio)},
                   scope='diagnostic inform/LogInfo only; no transition, callback, request, ordering or exit edits')
    (OUT / 'source.json').write_text(json.dumps(receipt, indent=2))
    with (OUT / 'gem5-build.log').open('w') as log:
        r = subprocess.run(['scons', '-j8', 'build/ARM/gem5.fast'], cwd=TREE, stdout=log, stderr=subprocess.STDOUT)
    receipt['gem5_build_exit'] = r.returncode
    (OUT / 'source.json').write_text(json.dumps(receipt, indent=2))
    if r.returncode: raise SystemExit(r.returncode)
    sources = [ROOT / 'modules/ubiomodule' / (s + '.cc') for s in (
        'ubio_main','UBCCController','ResidentDir','BackstoreSchemaA','BackstoreSchemaC',
        'BackstoreSchemaH64','BackstoreHostH64','NodeAddressMap','PeerExitCoordinator')]
    sources += [ROOT / 'modules/hamodule/FlatBitmapDirectory.cc', ROOT / 'modules/hamodule/HAController.cc']
    command = ['g++','-std=c++17','-O2','-Wall','-pthread', '-I/work/modules/ubiomodule',
        '-I/work/modules/ubiomodule/mem/ruby','-I/work/build/framework/include','-I/work',
        '-I/work/thirdparty/zeromq/include'] + list(map(str,sources)) + [
        '/work/build/framework/lib/libframework_local.a','-L/work/thirdparty/zeromq/lib',
        '-lzmq','-lpthread','-o',str(OUT/'ubio-diag')]
    with (OUT / 'ubio-build.log').open('w') as log:
        r = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT)
    receipt.update(ubio_build_exit=r.returncode, ubio_command=command)
    if r.returncode == 0:
        receipt.update(gem5_sha256=sha(TREE/'build/ARM/gem5.fast'), ubio_sha256=sha(OUT/'ubio-diag'))
    (OUT / 'source.json').write_text(json.dumps(receipt, indent=2))
    raise SystemExit(r.returncode)


if __name__ == '__main__':
    main()
