import json
import re
import sys
from pathlib import Path

chi = Path('/work/build/tigon/isolated/gem5/src/mem/ruby/protocol/chi')
msg = (chi / 'CHI-msg.sm').read_text()
ports = (chi / 'CHI-cache-ports.sm').read_text()

resp_enum = sorted(set(re.findall(r'^\s*(SnpResp(?!Data)\w*);', msg, re.M)))
data_enum = sorted(set(re.findall(r'^\s*(SnpRespData\w*);', msg, re.M)))
resp_block = re.search(r'bool p6_snoop_response :=(.*?);', ports, re.S).group(1)
data_block = re.search(r'bool p6_snoop_data :=(.*?);', ports, re.S).group(1)
resp_route = sorted(set(re.findall(r'CHIResponseType:(SnpResp\w*)', resp_block)))
data_route = sorted(set(re.findall(r'CHIDataType:(SnpRespData\w*)', data_block)))

out = {
    'source': str(chi),
    'response_enum': resp_enum,
    'response_routed': resp_route,
    'response_missing': sorted(set(resp_enum) - set(resp_route)),
    'response_extra': sorted(set(resp_route) - set(resp_enum)),
    'data_enum': data_enum,
    'data_routed': data_route,
    'data_missing': sorted(set(data_enum) - set(data_route)),
    'data_extra': sorted(set(data_route) - set(data_enum)),
    'counts': {
        'response_enum': len(resp_enum),
        'response_routed': len(resp_route),
        'data_enum': len(data_enum),
        'data_routed': len(data_route),
    },
}
print(json.dumps(out, indent=2))
if out['response_missing'] or out['response_extra'] or out['data_missing'] or out['data_extra']:
    sys.exit(1)
