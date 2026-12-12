#!/usr/bin/env python3
"""Apply the P5-only diagnostics patch, with exact baseline guards; no protocol changes."""
from pathlib import Path
import difflib
assert Path('/.dockerenv').exists(), 'Docker-only'
root = Path(__file__).resolve().parents[2]
base = root/'build/mysql_dsm/se-work/gem5/src/mem/ruby/protocol/chi/ep'
patch = []
def edit(name, changes):
    path=base/name
    old=path.read_text()
    if 'P5 evidence policy' in old:
        return
    new=old
    for before,after in changes:
        assert new.count(before)==1, (name,before[:100],new.count(before))
        new=new.replace(before,after)
    path.write_text(new)
    patch.extend(difflib.unified_diff(old.splitlines(True),new.splitlines(True),
                 'a/src/mem/ruby/protocol/chi/ep/'+name,'b/src/mem/ruby/protocol/chi/ep/'+name))
edit('EPBackend.hh',[
    ('    bool evidenceWindow(const cc::order::Stream&) const;',
     '    // P5 evidence policy: diagnostics only, never used by fence readiness.\n'
     '    bool expandedOrderEvidence() const;\n'
     '    bool evidenceWindow(const cc::order::Stream&) const;'),
    ('        auto i = _evidenceStreams.find(s);','        if (!expandedOrderEvidence()) return;\n        auto i = _evidenceStreams.find(s);')])
edit('EPBackend.cc',[
    ('    for (const auto &entry : streamState.audit) {',
     '    if (expandedOrderEvidence()) for (const auto &entry : streamState.audit) {'),
    ('    for (const auto &target : pending.targets) {',
     '    if (expandedOrderEvidence()) for (const auto &target : pending.targets) {'),
    ('    inform("[ORDER-FENCE] phase=BEGIN',
     '    if (expandedOrderEvidence()) inform("[ORDER-FENCE] phase=BEGIN'),
    ('    inform("[OUTER-FENCE] event=begin',
     '    if (expandedOrderEvidence()) inform("[OUTER-FENCE] event=begin'),
    ('            std::set<OrderHome> homes;',
     '            if (expandedOrderEvidence()) {\n            std::set<OrderHome> homes;'),
    ('            pending.snapshot = true;',
     '            } else {\n'
     '                inform("[ORDER-FENCE-SUMMARY] phase=SNAPSHOT node=%d cpu=%u generation=%lu "\n'
     '                       "fenceId=%lu cutSeq=%lu auditEntries=%lu targetCount=%lu expanded=0 tick=%lu\\n",\n'
     '                       _nodeId, f.stream.cpu, f.stream.generation, f.id, f.cut,\n'
     '                       _outerOrder.streams().at(f.stream).audit.size(), pending.targets.size(), curTick());\n'
     '            }\n'
     '            pending.snapshot = true;'),
    ('        if (pending.measurement == "scope") {','        if (expandedOrderEvidence() && pending.measurement == "scope") {'),
    ('        inform("[OUTER-FENCE] event=return','        if (expandedOrderEvidence()) inform("[OUTER-FENCE] event=return'),
    ('        inform("[ORDER-FENCE] phase=RETURN','        if (expandedOrderEvidence()) inform("[ORDER-FENCE] phase=RETURN'),
    ('        inform("[FENCE_RETURN] session=',
     '        if (!expandedOrderEvidence())\n'
     '            inform("[ORDER-FENCE-SUMMARY] phase=RETURN node=%d cpu=%u generation=%lu "\n'
     '                   "fenceId=%lu cutSeq=%lu pending=0 expanded=0 tick=%lu\\n",\n'
     '                   _nodeId, f.stream.cpu, f.stream.generation, f.id, f.cut, curTick());\n'
     '        if (expandedOrderEvidence()) inform("[FENCE_RETURN] session='),
    ('    const auto *entry = _outerOrder.find(stream, seq);\n    if (!entry) return;\n    std::string children;',
     '    if (!expandedOrderEvidence()) return;\n    const auto *entry = _outerOrder.find(stream, seq);\n    if (!entry) return;\n    std::string children;'),
    ('EPBackend::writeOrderEvidence(const std::string &record)\n{',
     'EPBackend::writeOrderEvidence(const std::string &record)\n{\n    if (!expandedOrderEvidence()) return;'),
    ('bool\nEPBackend::evidenceCandidate',
     '// P5 evidence policy. Failed/retry runs explicitly opt in at launch, so\n'
     '// their WHOLE prefix is available; no invented retrospective evidence.\n'
     'bool\nEPBackend::expandedOrderEvidence() const\n{\n'
     '    static const bool enabled = [] {\n'
     '        for (const char *key : {"EP_ORDER_EVIDENCE", "EP_ORDER_DIAGNOSTIC",\n'
     '                                "EP_ORDER_EVIDENCE_FAILED", "EP_ORDER_EVIDENCE_RETRY"}) {\n'
     '            const char *v = std::getenv(key);\n'
     '            if (v && std::string(v) == "1") return true;\n'
     '        }\n        return false;\n    }();\n    return enabled;\n}\n\n'
     'bool\nEPBackend::evidenceCandidate'),
    ('EPBackend::evidenceCandidate(const cc::order::Stream &stream) const\n{',
     'EPBackend::evidenceCandidate(const cc::order::Stream &stream) const\n{\n    if (!expandedOrderEvidence()) return false;'),
    ('EPBackend::evidenceWindow(const cc::order::Stream &stream) const\n{',
     'EPBackend::evidenceWindow(const cc::order::Stream &stream) const\n{\n    if (!expandedOrderEvidence()) return false;')])
if patch:
    (root/'build/mysql_dsm/order-evidence.patch').write_text(''.join(patch))
print('P5 evidence policy installed; protocol audit/targets/fenceReady/consumeFence unchanged')
