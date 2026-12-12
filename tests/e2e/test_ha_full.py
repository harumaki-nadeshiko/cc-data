import sys
from pathlib import Path
import unittest
import subprocess
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import run_ha_full as ha


class HAFullTest(unittest.TestCase):
    def test_permission_retry_uses_immutable_upload(self):
        self.assertTrue(Path('/.dockerenv').exists())
        root = Path(__file__).resolve().parents[2]
        source = (root / 'modules/ubiomodule/ubio_main.cc').read_text()
        method = source[source.index('    bool samePermissionPayload('):source.index('    void rememberPermission(')]
        program = r'''
#include "protocol/CoherenceMessage.hh"
#include <array>
#include <cstring>
#include <cassert>
using namespace cc::glob;
struct RequestContext { CoherenceMessage orderWire; std::array<uint8_t,64> data{}; bool hasData=false; };
struct Harness {
''' + method + r'''
};
int main() {
    Harness h; RequestContext c; CoherenceMessage retry;
    for (auto operation : {HAOperation::Read, HAOperation::Write}) {
        c.orderWire.b.haPermissionReq = UBHAPermissionReqBody{};
        c.orderWire.b.haPermissionReq.operation = operation;
        c.orderWire.b.haPermissionReq.byteMask = operation == HAOperation::Write ? 255 : 0;
        retry = c.orderWire;
        c.data.fill(99); c.hasData=true; // fetched response differs from upload
        assert(h.samePermissionPayload(c,retry));
        retry.b.haPermissionReq.data[17] ^= 1;
        assert(!h.samePermissionPayload(c,retry));
        retry=c.orderWire; retry.b.haPermissionReq.reserved[0] ^= 1;
        assert(!h.samePermissionPayload(c,retry));
        retry=c.orderWire; retry.b.haPermissionReq.byteMask ^= 1;
        assert(!h.samePermissionPayload(c,retry));
    }
}
'''
        with tempfile.TemporaryDirectory() as directory:
            cpp = Path(directory) / 'retry.cc'
            binary = Path(directory) / 'retry'
            cpp.write_text(program)
            subprocess.run(['g++', '-std=c++17', '-I' + str(root), str(cpp), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True)

    def test_exact_scope_and_lifecycle(self):
        selected, blocked = ha.items()
        self.assertEqual((len(selected), len(blocked)), (181, 24))
        self.assertEqual(len({i['item_id'] for i in selected + blocked}), 205)
        self.assertTrue(all(i['arm'] == 'ha-vi' for i in selected + blocked))
        self.assertTrue(all(i['tc'] == 254 and i['variant'] != 'llsc-pair' for i in blocked))
        self.assertTrue(all(i['rounds'] == (3 if i['group'] == 'negative' else 1000) for i in selected))

    def test_complete_sample_contracts(self):
        selected, _ = ha.items()
        sample = ha.sample_items(selected)
        key = lambda i: tuple(i.get(k) for k in ('tc', 'variant', 'domain', 'entry', 'llsc_mode'))
        self.assertEqual({key(i) for i in selected}, {key(i) for i in sample})
        self.assertEqual({i['topo'] for i in sample}, set(ha.base.TOPOS))
        self.assertTrue(all(i in selected for i in sample))
        self.assertTrue(all(i['watchdog_sample_sec'] == 5 and i['watchdog_stall_sec'] == 120 for i in sample))

    def test_ha_environment_and_test_only_gate(self):
        selected, _ = ha.items()
        for old in selected:
            item = dict(old, session_id=123)
            env = ha.base.environment(item, Path('/disk/run'), 'run', Path('/ipc'))
            self.assertEqual(env['EP_HA_PROFILE'], 'ha-vi')
            if item['stage'] != 'regression':
                self.assertEqual(env['EP_SE_PRIMITIVES'], '1' if item['tc'] in (260, 262, 263) else '0')


if __name__ == '__main__':
    unittest.main()
