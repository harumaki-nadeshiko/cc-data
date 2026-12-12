#!/usr/bin/env python3
"""P5-only CHI private-hazard response ownership fix.

Invariant: a response is delivered to the TBE that expects it.
* Normal CHI snoop hazard (snoop TBE has is_req_hazard, demand not frozen):
  SnpResp_* belong to the snoop TBE.
* UBCC invalidate-first control hazard (hazard demand has ubccDemandFrozen):
  late demand responses/data are buffered on the frozen demand TBE.

Only the response/data TBE selection changes; transitions, expected maps,
fence/order logic and the CHI state table are untouched.
"""
import difflib
import re
from pathlib import Path

assert Path('/.dockerenv').exists(), 'Docker-only'
root = Path(__file__).resolve().parents[2]
path = (root / 'build/mysql_dsm/se-work/gem5/src/mem/ruby/protocol/chi/'
        'CHI-cache-ports.sm')
old = path.read_text()
if 'Only a frozen UBCC control-hazard demand' in old:
    print('P5 L2 hazard dispatch fix already applied')
    raise SystemExit(0)

rsp_old = re.compile(
    r"        if \(is_valid\(tbe\) && tbe\.is_snp_tbe && tbe\.is_req_hazard &&\n"
    r"            in_msg\.type != CHIResponseType:CompAck\) \{\n"
    r"          tbe := getHazardTBE\(tbe\);\n"
    r"(?:          //[^\n]*\n)?"
    r"          tbe\.ubccDemandRedrive := true;\n"
    r"        \}")
rsp_new = (
    "        // Only a frozen UBCC control-hazard demand buffers late demand\n"
    "        // responses. During a normal snoop hazard the snoop TBE is the\n"
    "        // only TBE expecting SnpResp_* and must consume them itself.\n"
    "        if (is_valid(tbe) && tbe.is_snp_tbe && tbe.is_req_hazard &&\n"
    "            in_msg.type != CHIResponseType:CompAck) {\n"
    "          TBE hazard_tbe := getHazardTBE(tbe);\n"
    "          if (hazard_tbe.ubccDemandFrozen) {\n"
    "            tbe := hazard_tbe;\n"
    "            // Late demand response while frozen: force a re-drive.\n"
    "            tbe.ubccDemandRedrive := true;\n"
    "          }\n"
    "        }")
dat_old = re.compile(
    r"      if \(is_valid\(dtbe\) && dtbe\.is_snp_tbe && dtbe\.is_req_hazard\) \{\n"
    r"        dtbe := getHazardTBE\(dtbe\);\n"
    r"(?:        //[^\n]*\n)?"
    r"        dtbe\.ubccDemandRedrive := true;\n"
    r"      \}")
dat_new = (
    "      // Only a frozen UBCC control-hazard demand buffers late demand data;\n"
    "      // a normal snoop hazard keeps SnpRespData on the snoop TBE.\n"
    "      if (is_valid(dtbe) && dtbe.is_snp_tbe && dtbe.is_req_hazard) {\n"
    "        TBE hazard_tbe := getHazardTBE(dtbe);\n"
    "        if (hazard_tbe.ubccDemandFrozen) {\n"
    "          dtbe := hazard_tbe;\n"
    "          dtbe.ubccDemandRedrive := true;\n"
    "        }\n"
    "      }")
assert len(rsp_old.findall(old)) == 1, 'rspIn baseline changed'
assert len(dat_old.findall(old)) == 1, 'datIn baseline changed'
new = rsp_old.sub(lambda _: rsp_new, old)
new = dat_old.sub(lambda _: dat_new, new)
assert '          tbe := getHazardTBE(tbe);' not in new, 'unconditional rsp redirect remains'
assert '        dtbe := getHazardTBE(dtbe);' not in new, 'unconditional data redirect remains'
path.write_text(new)
diff = ''.join(difflib.unified_diff(
    old.splitlines(True), new.splitlines(True),
    'a/src/mem/ruby/protocol/chi/CHI-cache-ports.sm',
    'b/src/mem/ruby/protocol/chi/CHI-cache-ports.sm'))
(root / 'build/mysql_dsm/l2-hazard-dispatch.patch').write_text(diff)
(root / 'apps/mysql_dsm/l2-hazard-dispatch.patch').write_text(diff)
print('P5 L2 private-hazard dispatch fix applied; transitions unchanged')
