"""Private fault UBIO: target ReadReq is received, recorded and not answered."""
from pathlib import Path
import subprocess,json,hashlib,os
assert Path('/.dockerenv').exists()
root=Path(__file__).resolve().parents[2];out=root/'build/tigon'/os.environ.get('P6_FAULT_BUILD_NAME','a-p0-fault-home-20261124');out.mkdir(exist_ok=False)
mod=root/'modules/ubiomodule';t=(mod/'ubio_main.cc').read_text()
anchor='            const bool homeRecovery = coh->h.type == CoherenceMessageType::OuterFenceReq ||'
assert t.count(anchor)==1
code='''            if (std::getenv("P6_TEST_POST_BARRIER_DROP") &&
                coh->h.type==CoherenceMessageType::ReadReq && coh->h.homeLinePa==0x17fff000ULL) {
                static FILE *f=nullptr; static unsigned count=0;
                if(!f) f=std::fopen("/work/post-barrier-fault.jsonl","wx");
                if(f && count++<64) {
                    std::fprintf(f,"{\\"pa\\":\\"0x17fff000\\",\\"reqId\\":%lu,\\"owner\\":\\"fault-home-response-suppression\\",\\"phase\\":\\"READ_RECEIVED_NO_RESPONSE\\",\\"home\\":%d,\\"requester\\":%u,\\"kind\\":\\"ReadReq\\",\\"tick\\":%lu}\\n",coh->h.reqId,nid,coh->h.requesterNode,tick);
                    std::fflush(f);
                }
                m=ReceiveMessage(port,tick,&st);continue;
            }
'''
p=out/'ubio_main.cc';p.write_text(t.replace(anchor,code+anchor))
sources=[p]+[mod/(n+'.cc') for n in ('UBCCController','ResidentDir','BackstoreSchemaA','BackstoreSchemaC','BackstoreSchemaH64','BackstoreHostH64','NodeAddressMap','PeerExitCoordinator')]+[root/'modules/hamodule'/n for n in ('FlatBitmapDirectory.cc','HAController.cc')]
cmd=['g++','-std=c++17','-O2','-pthread','-I'+str(mod),'-I'+str(mod/'mem/ruby'),'-I'+str(root/'build/framework/include'),'-I'+str(root),'-I'+str(root/'thirdparty/zeromq/include')]+list(map(str,sources))+[str(root/'build/framework/lib/libframework_local.a'),'-L'+str(root/'thirdparty/zeromq/lib'),'-lzmq','-lpthread','-o',str(out/'ubio')]
(out/'command.json').write_text(json.dumps(cmd))
with (out/'build.log').open('w') as log:subprocess.run(cmd,stdout=log,stderr=subprocess.STDOUT,check=True)
(out/'manifest.json').write_text(json.dumps({str(x.relative_to(root)):hashlib.sha256(x.read_bytes()).hexdigest() for x in [p,out/'ubio']},indent=2))
