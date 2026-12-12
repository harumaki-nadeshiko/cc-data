#!/usr/bin/env python3
"""Apply lifecycle observation exports only in the remote private P4 tree."""
import difflib
import hashlib
import json
from pathlib import Path
import subprocess

ROOT = Path('/work')
TREE = ROOT/'build/tigon/isolated/gem5'
OUT = ROOT/'quiescence-build'


def edit(p, old, new):
    s=p.read_text()
    assert s.count(old)==1,(str(p),old)
    (OUT/(p.name+'.before')).write_text(s)
    p.write_text(s.replace(old,new))
    (OUT/(p.name+'.patch')).write_text(''.join(difflib.unified_diff(s.splitlines(True),
        p.read_text().splitlines(True),fromfile='before/'+p.name,tofile='after/'+p.name)))


def main():
    assert Path('/.dockerenv').exists()
    OUT.mkdir(exist_ok=False)
    adapter=TREE/'src/mem/ruby/protocol/chi/ep/UBAdapter.cc'
    # Export read-only lifecycle hook without regenerating SimObject parameters.
    edit(adapter,'} // namespace ruby\n} // namespace gem5', '''extern "C" uint64_t p4QuiescencePending() {
    uint64_t pending = 0;
    for (auto *system : System::systemList) {
        // EPBackend is discoverable via the SimObject registry; the free
        // function below is implemented alongside its public counter API.
        (void)system;
    }
    extern uint64_t p4BackendResponsibilities();
    pending = p4BackendResponsibilities();
    return pending;
}
} // namespace ruby
} // namespace gem5''')
    backend=TREE/'src/mem/ruby/protocol/chi/ep/EPBackend.cc'
    # Existing constructor registers a private diagnostic list; no request or
    # exit callback semantics touched. Use SimObject::find avoids new state.
    old='} // namespace ruby\n} // namespace gem5'
    edit(backend,old,'''extern "C" uint64_t p4BackendResponsibilities() {
    uint64_t pending = 0;
    bool found = false;
    for (int n = 0; n < 8; ++n) {
        const std::string path = "system.ruby.ep_snf_node"+std::to_string(n)+".ctrl.ep_backend";
        auto *backend = dynamic_cast<EPBackend *>(SimObject::find(path.c_str()));
        if (!backend) continue;
        found = true;
        pending += backend->exitResponsibilities();
        backend->printOuterOrderState(false);
    }
    return found ? pending : UINT64_MAX;
}
} // namespace ruby
} // namespace gem5''')
    ubio=ROOT/'modules/ubiomodule/ubio_main.cc'
    edit(ubio,'        // 3. Advance tick via safeTs', '''        // P4-only read-only Home/transport receipt. No admission/drop behavior
        // changes: gem5 must remain alive until the P4 controller permits exit.
        if (const char *dir = std::getenv("P4_QUIESCENCE_DIR")) {
            static uint64_t last = 0;
            if (tick >= last + 1000000) {
                last = tick;
                std::string snapshot = ubcc ? ubcc->responsibilitySnapshot(false) : "";
                std::istringstream words(snapshot);
                std::map<std::string,uint64_t> values;
                std::string word;
                while (words >> word) {
                    const auto pos = word.find('=');
                    if (pos == std::string::npos) continue;
                    const auto value = word.substr(pos+1);
                    if (!value.empty() && value.find_first_not_of("0123456789") == std::string::npos)
                        values[word.substr(0,pos)] = std::strtoull(value.c_str(),nullptr,10);
                }
                values["tick"] = tick;
                values["pending_responses"] = reliableResponses.size();
                values["delayed_messages"] = g_delayedQueue.size();
                if (host) {
                    values["pending_data_requests"] = host->pendingDataRequests.size()+host->pendingDataResponses.size()+host->dsmData.pendingCount;
                    values["pending_fills"] = host->_pendingFills.size();
                    values["pending_backstore_acks"] = host->_pendingBackstoreAcks.size();
                    values["meta_pending"] = host->_metaRNF._pendingReads.size()+host->_metaRNF._pendingWrites.size()+host->_metaRNF._pendingLineReads.size()+host->_metaRNF._pendingLineWrites.size();
                    values["meta_deferred"] = host->_metaRNF._deferredCount;
                }
                const std::string file = std::string(dir)+"/home-"+std::to_string(nid)+".json";
                FILE *f = std::fopen((file+".tmp").c_str(),"w");
                panic_if(!f,"P4 Home observation file unavailable");
                std::fprintf(f,"{"); bool first=true;
                for (const auto &v : values) {
                    std::fprintf(f,"%s\\"%s\\":%lu",first?"":",",v.first.c_str(),v.second); first=false;
                }
                std::fprintf(f,"}\\n"); std::fclose(f);
                panic_if(std::rename((file+".tmp").c_str(),file.c_str()),"P4 Home receipt rename failed");
            }
        }
        // 3. Advance tick via safeTs''')
    network=ROOT/'modules/networksim/networksim_main.cc'
    edit(network,'        uint64_t minTs = UINT64_MAX;', '''        if (const char *dir = std::getenv("P4_QUIESCENCE_DIR")) {
            static uint64_t last = 0;
            if (_tick >= last+1000000) {
                last = _tick;
                const std::string file=std::string(dir)+"/network.json";
                FILE *f=std::fopen((file+".tmp").c_str(),"w");
                if (!f) { std::perror("P4 network receipt"); std::exit(1); }
                std::fprintf(f,"{\\"tick\\":%lu,\\"pending\\":%lu}\\n",_tick,_fifo.size());
                std::fclose(f);
                if (std::rename((file+".tmp").c_str(),file.c_str())) { std::perror("P4 network receipt rename"); std::exit(1); }
            }
        }
        uint64_t minTs = UINT64_MAX;''')
    receipt=dict(scope='P4 lifecycle read-only counters + Home/network receipt observers; no transitions/drop/admission changes',
        sources={str(p):hashlib.sha256(p.read_bytes()).hexdigest() for p in (adapter,backend,ubio,network)})
    (OUT/'sources.json').write_text(json.dumps(receipt,indent=2))
    with (OUT/'objects.log').open('w') as f:
        r=subprocess.run(['scons','-j8','build/ARM/mem/ruby/protocol/chi/ep/UBAdapter.fo',
            'build/ARM/mem/ruby/protocol/chi/ep/EPBackend.fo'],cwd=TREE,stdout=f,stderr=subprocess.STDOUT)
    raise SystemExit(r.returncode)


if __name__=='__main__': main()
