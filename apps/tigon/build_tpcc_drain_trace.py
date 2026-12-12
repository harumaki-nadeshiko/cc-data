"""Private UBIO logging-only diagnostic. Never overwrite a06 or production source."""
from pathlib import Path
import subprocess,json,hashlib
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2]
out=root/'build/tigon/tpcc-drain-trace-20261124'
out.mkdir(exist_ok=False)
source=root/'modules/ubiomodule/ubio_main.cc'
text=source.read_text()
needle='            const bool homeRecovery = coh->h.type == CoherenceMessageType::OuterFenceReq ||'
assert text.count(needle)==1
trace='''            // Diagnostic only: separate bounded file survives main-log truncation.
            if (tick >= 20000000000ULL && std::getenv("P6_DRAIN_TRACE")) {
                static FILE *traceFile = nullptr;
                static uint64_t traceCount = 0, targetCount = 0;
                const bool target = coh->h.homeLinePa == 0x100214c0ULL;
                if (target) ++targetCount;
                const bool selected = traceCount < 4096 ||
                    (target && (targetCount <= 64 || !(targetCount & (targetCount-1))));
                if (selected) {
                    if (!traceFile) {
                        char name[128]; std::snprintf(name,sizeof(name),"/work/drain-trace-%d-%d.log",nid,sid);
                        traceFile=std::fopen(name,"wx");
                    }
                    ++traceCount;
                    if (traceFile) {
                        std::fprintf(traceFile,"RX tick=%lu local=%d:%d gem5Done=%d net=%d type=%s pa=%#lx localPa=%#lx reqId=%lu epoch=%lu home=%u:%u src=%u:%u dst=%u:%u requester=%u flags=%u stream=%lu:%u:%u:%lu seq=%lu",
                            tick,nid,sid,gem5Done,fromNetwork,coherenceMsgTypeName(coh->h.type),
                            coh->h.homeLinePa,coh->h.localLinePa,coh->h.reqId,coh->h.epoch,
                            coh->h.homeNode,coh->h.homeSocket,coh->h.srcNode,coh->h.srcSocket,
                            coh->h.dstNode,coh->h.dstSocket,coh->h.requesterNode,coh->h.flags,
                            coh->h.order.stream.session,coh->h.order.stream.cpu,coh->h.order.stream.context,
                            coh->h.order.stream.generation,coh->h.order.seq);
                        if(coh->h.type==CoherenceMessageType::ReadReq)
                            std::fprintf(traceFile," perm=%d parent=%lu parentEpoch=%lu phaseGen=%lu",
                                int(coh->b.readReq.neededPerm),coh->b.readReq.parentReqId,
                                coh->b.readReq.parentEpoch,coh->b.readReq.phaseGeneration);
                        std::fprintf(traceFile,"\\n"); std::fflush(traceFile);
                    }
                }
            }
'''
text=text.replace(needle,trace+needle)
private=out/'ubio_main.cc';private.write_text(text)
mod=root/'modules/ubiomodule'
sources=[private]+[mod/(n+'.cc') for n in ('UBCCController','ResidentDir','BackstoreSchemaA',
 'BackstoreSchemaC','BackstoreSchemaH64','BackstoreHostH64','NodeAddressMap','PeerExitCoordinator')]
sources += [root/'modules/hamodule'/n for n in ('FlatBitmapDirectory.cc','HAController.cc')]
cmd=['g++','-std=c++17','-O2','-Wall','-pthread','-I'+str(mod),'-I'+str(mod/'mem/ruby'),
 '-I'+str(root/'build/framework/include'),'-I'+str(root),'-I'+str(root/'thirdparty/zeromq/include')]
cmd+=list(map(str,sources))+[str(root/'build/framework/lib/libframework_local.a'),
 '-L'+str(root/'thirdparty/zeromq/lib'),'-lzmq','-lpthread','-o',str(out/'ubio')]
with (out/'build.log').open('w') as log:subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,check=True)
(out/'manifest.json').write_text(json.dumps({str(p.relative_to(root)):hashlib.sha256(p.read_bytes()).hexdigest() for p in sources+[out/'ubio']},indent=2))
