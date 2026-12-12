"""Classes 1->4: exact ownership, real ingress faults, budgets and tooling."""
import errno
import gzip
import json
import os
import copy
import re
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import run_phase1_wrapup_matrix as matrix
from run_remaining_design_smoke import merge_passes
import memory_order_verify as mv
from protocol_watchdog import LogReader, Progress
from test_memory_order_verify import fixture, EvidenceTrace, event
from test_closed_evidence import disk_trace


class RemainingDesignTests(unittest.TestCase):
    def test_resume_requires_strict_receipts_and_keeps_historical_identity(self):
        with tempfile.TemporaryDirectory(dir=ROOT / 'logs') as tmp:
            root = Path(tmp)
            identity = dict(workload_sha256='workload', model_sha256='model', source_sha256='new')
            item = dict(item_id='test', tc=262, rounds=1000, identity=identity)
            old = dict(item, identity=dict(identity, source_sha256='old'), status='PASS',
                verified=True, verify_executed=True, exit_code=0, watchdog_status='PASS_WATCHDOG',
                child_exit_codes={'gem5_node0':0})
            for mutation in ({}, {'verified':False}, {'verify_executed':False},
                             {'watchdog_status':'FAIL_STALL'}, {'rounds':1},
                             {'inconclusive':True}, {'exit_code':1}):
                (root/'results.json').write_text(json.dumps([dict(old, **mutation)]))
                rows, audit = merge_passes([root], [item])
                self.assertEqual(len(rows), int(not mutation))
                if rows:
                    self.assertEqual(rows['test']['identity']['source_sha256'], 'old')
                    self.assertTrue(rows['test']['historical_identity_preserved'])

    def test_clear_full_tuple_and_disabled_gate(self):
        self.assertTrue(Path('/.dockerenv').exists(), 'Docker required')
        program = r'''
#include "protocol/TestOnlyOrderFaults.hh"
#include <cassert>
using namespace cc::glob;
int main() {
  CoherenceMessage q, r;
  q.h.type=CoherenceMessageType::ClearReq; r.h.type=CoherenceMessageType::ClearResp;
  q.h.srcNode=r.h.dstNode=1; q.h.srcSocket=r.h.dstSocket=1;
  q.h.dstNode=r.h.srcNode=q.h.homeNode=r.h.homeNode=3;
  q.h.dstSocket=r.h.srcSocket=q.h.homeSocket=r.h.homeSocket=1;
  q.h.reqId=r.h.reqId=559; q.h.epoch=r.h.epoch=6;
  q.h.homeLinePa=r.h.homeLinePa=0x10206000;
  q.h.order.stream=r.h.order.stream={42,0,0,19}; q.h.order.seq=r.h.order.seq=6;
  assert(cc::testonly::clearResponseMatches(q,r));
  auto old=q;
  cc::order::setInjectionEpoch(old.h.order, (0x121ULL<<32)|1);
  assert(cc::testonly::queueAckStamp(old.h.order));
  assert(cc::testonly::sameClearRequest(old,old));
  for(int i=0;i<5;++i) {
    auto bad=old;
    switch(i) {
    case 0: bad.h.reqId++; break; case 1: bad.h.epoch++; break;
    case 2: bad.h.srcSocket++; break; case 3: bad.h.order.stream.session++; break;
    case 4: cc::order::setInjectionEpoch(bad.h.order, (0x122ULL<<32)|1); break;
    }
    assert(!cc::testonly::sameClearRequest(old,bad));
  }
  for(int i=0;i<10;++i) {
    auto bad=r;
    switch(i) {
    case 0: bad.h.reqId++; break; case 1: bad.h.epoch++; break;
    case 2: bad.h.srcNode++; break; case 3: bad.h.srcSocket++; break;
    case 4: bad.h.dstSocket++; break; case 5: bad.h.homeLinePa+=64; break;
    case 6: bad.h.order.stream.session++; break;
    case 7: bad.h.order.stream.generation++; break;
    case 8: bad.h.order.seq++; break; case 9: bad.h.homeSocket++; break;
    }
    assert(!cc::testonly::clearResponseMatches(q,bad));
  }
  setenv("EP_SE_PRIMITIVES","0",1); assert(!cc::testonly::enabled());
  assert(cc::testonly::LateClearTicks>cc::testonly::OldTombstoneTicks);
}'''
        with tempfile.TemporaryDirectory() as tmp:
            cpp, exe = Path(tmp) / 'clear.cc', Path(tmp) / 'clear'
            cpp.write_text(program)
            subprocess.run(['g++', '-std=c++17', '-I' + str(ROOT), str(cpp), '-o', str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_actual_async_cleanup_is_only_registered_and_tuple_owned(self):
        ua = (ROOT / 'gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc').read_text()
        call = ua.index('_backend->finishTestOnlyAsyncClear(req)')
        owner = ua.rfind('if (cc::testonly::enabled() && async !=', 0, call)
        self.assertGreater(owner, 0)
        self.assertIn('clearResponseMatches(req, *coh)', ua[owner:call])
        ep = (ROOT / 'gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc').read_text()
        body = ep[ep.index('EPBackend::finishTestOnlyAsyncClear'):ep.index('EPBackend::testDeliveryHold')]
        for field in ('txn.testOnlyAsync', 'txn.asyncOrder', 'txn.baseEpoch', 'txn.sourceAdapter', 'txn.homeNode'):
            self.assertIn(field, body)
        self.assertLess(body.index('fatal_if'), body.index('_pendingGrantTxns.erase'))

    def test_real_payload_receive_and_transport_fault_not_callback_counter(self):
        ep = (ROOT / 'gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc').read_text()
        seq = (ROOT / 'gem5/src/mem/ruby/system/Sequencer.cc').read_text()
        self.assertIn('std::vector<uint8_t>(bytes, bytes + pkt->getSize())', seq)
        self.assertIn('pkt->setData(payload.data())', seq)
        body = ep[ep.index('EPBackend::receiveOuterStoreData'):ep.index('EPBackend::testOnlyQueueAck')]
        self.assertLess(body.index('_storeDataArrivals.emplace'), body.index('traceOuterQueue("DATA"'))
        self.assertLess(body.index('first.deliver(first.payload)'), body.index('next.deliver(next.payload)'))
        ua = (ROOT / 'gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc').read_text()
        self.assertIn('transportSendReliable(f.request) || !transportSendReliable(f.request)', ua)
        self.assertNotIn('++_queueAckDuplicated', ep[ep.index('EPBackend::notifyOuterAccessPublished'):ep.index('EPBackend::cancelOuterAccess')])

    def test_ack_emitter_has_full_queue_and_wire_identity(self):
        ep = (ROOT / 'gem5/src/mem/ruby/protocol/chi/ep/EPBackend.cc').read_text()
        body = ep[ep.index('EPBackend::noteTestOnlyQueueAck'):ep.index('EPBackend::normalizeOuterAccess')]
        fields = set(re.findall(r'(\w+)=%', body))
        self.assertTrue(set(('session', 'node', 'socket', 'cpu', 'contextGeneration',
            'orderSeq', 'commitId', 'line', 'stage', 'reqId', 'epoch', 'home',
            'wireSession', 'wireGeneration', 'wireOrderSeq', 'injectionEpoch')) <= fields)
        self.assertIn('_archStoreCommitIds.find({parent.stream, parent.seq})', body)
        ua = (ROOT / 'gem5/src/mem/ruby/protocol/chi/ep/UBAdapter.cc').read_text()
        self.assertIn('replayTestOnlyQueueClear(parent, homePa', ep)
        self.assertIn('QueueClearFault{request, parent, std::move(completion)}', ua)
        self.assertIn('clearResponseMatches(f.request, *coh)', ua)

    def test_ack_all_capacity_stages_and_strict_negatives(self):
        golden = EvidenceTrace(262, 'ack-loss', ('capacity-1', 'capacity-2', 'capacity-default'))
        for stage, capacity in zip(golden.stages(), (1, 2, 64)):
            golden.records['ORDER-QUEUE'].append(dict(phase='SUMMARY', stage=stage,
                capacity=str(capacity), maxDepth=str(capacity), rejected='1', retried='1',
                independentProgress='1', ackLost='1', ackDuplicated='1',
                lateClearTicks='20000001', oldTombstoneTicks='10000000'))
            for identity in range(1, max(2, capacity) + 1):
                times = ((identity*4, identity*4+1, identity*4+2, identity*4+3)
                    if capacity == 1 else (identity, 100+identity, 200+identity, 300+identity))
                for phase, tick in zip(('ADMIT', 'DATA', 'APPLY', 'COMPLETE'), times):
                    golden.records['ORDER-QUEUE'].append(event(phase, tick, stage=stage,
                        commitId=identity, orderSeq=identity, depth=min(identity, capacity)))
            for phase in ('REJECT', 'RETRY', 'ACK_DROP', 'ACK_DUPLICATE', 'LATE_CLEAR'):
                golden.records['ORDER-QUEUE'].append(event(phase, 250, stage=stage,
                    commitId=1, orderSeq=1, delayTicks=20000001))
        for stage in golden.stages():
            for fault in (None, 'zero-drop', 'socket', 'commitId', 'orderSeq', 'short-late'):
                t = copy.deepcopy(golden)
                for e in t.get('ORDER-QUEUE'):
                    if e['stage'] != stage: continue
                    if fault == 'zero-drop' and e['phase'] == 'SUMMARY': e['ackLost'] = '0'
                    if fault in ('socket', 'commitId', 'orderSeq') and e['phase'] == 'ACK_DROP':
                        e[fault] = '999'
                    if fault == 'short-late' and e['phase'] == 'LATE_CLEAR': e['delayTicks'] = '1'
                disk = disk_trace(t)
                try:
                    for trace in (t, disk):
                        with self.subTest(stage=stage, fault=fault, disk=hasattr(trace, 'db')):
                            if fault is None: mv.check_queue(trace)
                            else:
                                with self.assertRaises((ValueError, KeyError)): mv.check_queue(trace)
                finally: disk.close()

    def test_simulation_floors_separate_from_stall_and_checker(self):
        for tc, topo, floor in ((260, '2n2s', 24000), (263, '8n1s', 12000)):
            item = dict(tc=tc, topo=topo, rounds=1000, variant='acquire-rmw-relay' if tc == 263 else 'dmb-ish')
            d = matrix.freeze_deadline(item)
            self.assertEqual(d['simulation_timeout_sec'], floor)
            self.assertEqual((d['watchdog_sample_sec'], d['watchdog_stall_sec']), (5, 120))
            self.assertNotIn('checker_timeout_sec', d)
        a = dict(item, concurrency_slots=128)
        self.assertNotEqual(matrix.budget_profile(a), matrix.budget_profile(dict(a, concurrency_slots=384)))

    def test_index_vm_receipts_and_unified_scratch(self):
        _, lines = fixture(260, 'dsb-osh')
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'EP_CHECKER_SCRATCH_ROOT': tmp}), \
                mock.patch.object(mv, 'progress') as receipt:
            # Enough actual rows to execute >1M VM instructions in CREATE INDEX.
            lines += ['[ORDER-DUMMY] orderSeq=%d fenceId=%d session=1 node=0 cpu=0 contextGeneration=1\n' % (i, i) for i in range(90000)]
            t = mv.Trace(260, lines)
            try:
                self.assertEqual(Path(t._store.name).parent, Path(tmp))
                self.assertEqual(os.environ['SQLITE_TMPDIR'], tmp)
                work = [c.args for c in receipt.call_args_list if c.args[0].startswith('sqlite-vm:index:')]
                self.assertTrue(work)
                self.assertTrue(all(b[1] > a[1] for a, b in zip(work, work[1:])))
            finally:
                t.close(); t.close()

    def test_reader_high_compression_fairness_closed_eof_and_truncation(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / 'a.oev.gz', Path(tmp) / 'b.log'
            a.write_bytes(gzip.compress(b'nonbusiness\n' * 300000))
            b.write_text('[ORDER_ROUND_DONE] tc=261 round=0 errors=0\n')
            p = Progress(0)
            reader = LogReader(lambda: [a, b], p, decoded_budget=4096)
            reader.scan()
            self.assertEqual(p.business, 1)
            self.assertFalse(reader.caught_up)
            self.assertTrue(reader.compressed_pending)
            reader.drain(30)
            self.assertTrue(reader.caught_up)
            a.write_bytes(a.read_bytes()[:-8])
            broken = LogReader(lambda: [a], Progress(0), decoded_budget=1048576)
            with self.assertRaisesRegex(ValueError, 'incomplete/checksum'):
                broken.drain(30)

    def test_retired_directory_only_enoent_is_tolerated(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'gone').write_text('x')
            disk = matrix.DiskAdmission(root, reserve=0)
            original = Path.stat
            def stat(path, *a, **kw):
                if path.name == 'gone': raise FileNotFoundError(errno.ENOENT, 'retired')
                return original(path, *a, **kw)
            with mock.patch.object(Path, 'stat', stat): disk.check(root)
            for error in (errno.EIO, errno.EACCES):
                def fail(path, *a, **kw):
                    if path.name == 'gone': raise OSError(error, 'injected')
                    return original(path, *a, **kw)
                with mock.patch.object(Path, 'stat', fail), self.assertRaises(OSError): disk.check(root)


if __name__ == '__main__':
    unittest.main()
