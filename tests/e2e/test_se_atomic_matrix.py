import importlib.util
import argparse
import json
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
import unittest
import concurrent.futures
import resource
from unittest import mock

spec = importlib.util.spec_from_file_location('matrix', Path(__file__).resolve().parents[2] / 'scripts/run_se_atomic_matrix.py')
matrix = importlib.util.module_from_spec(spec)
spec.loader.exec_module(matrix)


class MatrixTest(unittest.TestCase):
    def test_streaming_header_cross_chunk_tail_fatal_long_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'raw.log'
            fatal = b'src/mem/test.cc:254: fatal: original cause\xff\n'
            for prefix in (b'', b'x' * (65536 - 29) + b' ', b'normal\n' * 200000,
                           b'x' * (4 * 65536) + b' '):
                path.write_bytes(prefix + fatal + b'panic: second\n')
                result = matrix.logs.first_fatal(path)
                self.assertEqual(result['fatal_line'], 254)
                self.assertEqual(result['failure_stage'], 'fatal')
                self.assertLessEqual(len(result['fatal_message']), 4096)
                self.assertEqual(result['raw_log_path'], str(path))
            path.write_bytes(b'x' * (4 * 65536))
            self.assertIsNone(matrix.logs.first_fatal(path))
            path.write_bytes(b'x' * (matrix.logs.MAX_LINE + 1))
            records = list(matrix.logs.lines(path))
            self.assertTrue(records and records[0].truncated)

    def test_16_concurrent_bounded_metadata_readers(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'raw.log'
            with path.open('wb') as stream:
                for _ in range(128):
                    stream.write(b'ordinary line\n' * 4096)
                stream.write(b'test.cc:88: panic: tail\n')
            original = Path.open
            class Bounded:
                def __init__(self, stream): self.stream = stream
                def __enter__(self): self.stream.__enter__(); return self
                def __exit__(self, *args): return self.stream.__exit__(*args)
                def read(self, n=-1):
                    self_outer.assertGreater(n, 0)
                    self_outer.assertLessEqual(n, 65536)
                    return self.stream.read(n)
            self_outer = self
            with mock.patch.object(Path, 'read_text', side_effect=AssertionError('unbounded')):
                with mock.patch.object(Path, 'open', side_effect=lambda p, *a, **k:
                                       Bounded(original(p, *a, **k)), autospec=True):
                    with concurrent.futures.ThreadPoolExecutor(max_workers=16) as pool:
                        results = list(pool.map(matrix.logs.first_fatal, [path] * 16))
            self.assertTrue(all(r['fatal_line'] == 88 for r in results))

    @unittest.skipUnless(__import__('os').environ.get('UBCC_LARGE_LOG_TEST') == '1',
                         'opt-in 4/8 GiB streaming stress')
    def test_4g_8g_sparse_logs_constant_buffer(self):
        # Sparse binary fixtures exercise every logical byte without consuming
        # 8 GiB of physical disk. No newline also exercises bounded token state.
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'raw.log'
            fatal = b' source.cc:418: fatal: original sparse diagnostic\xff\n'
            receipts = []
            for size in (4 * 2**30, 8 * 2**30):
                for position in (0, 65536 - 29, size - len(fatal)):
                    with path.open('wb') as stream:
                        stream.truncate(size)
                        stream.seek(position)
                        stream.write(fatal)
                    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                    result = matrix.logs.first_fatal(path)
                    self.assertEqual(result['fatal_line'], 418)
                    self.assertEqual(result['fatal_file'], 'source.cc')
                    self.assertLessEqual(len(result['fatal_message']), 4096)
                    receipts.append(dict(size=size, fatal_offset=position,
                        rss_before_kib=before,
                        rss_peak_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                        chunk_bytes=matrix.logs.CHUNK, line_buffer_bytes=matrix.logs.MAX_LINE))
            print('[BOUNDED-LARGE-LOG] ' + json.dumps(receipts))
    def test_explicit_mode_contract_not_entry_inference(self):
        for tc in (250,251,252,255):
            for entry in ('lse','llsc'):
                item=dict(tc=tc,entry=entry)
                self.assertEqual(matrix.item_contract(item)['llsc_mode'],'legacy')
                self.assertEqual(matrix.item_contract(item)['contract'],'legacy-cache-invalidation')
                item.update(llsc_mode='token',contract='token-cancel-safety')
                self.assertEqual(matrix.item_contract(item)['llsc_mode'],'token')
                item['contract']='legacy-cache-invalidation'
                with self.assertRaisesRegex(ValueError,'mode/contract mismatch'):
                    matrix.item_contract(item)
    def test_failure_provenance_keeps_raw_fatal_and_modes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/'child_status_tc250').mkdir()
            (root/'child_status_tc250/gem5_node0.exit').write_text('1\n')
            (root/'gem5_tc250_node0').mkdir()
            fatal='src/mem/ruby/system/Sequencer.cc:254: fatal: wrong request type entered HA read gate'
            (root/'gem5_tc250_node0/stderr.log').write_text(fatal+'\n')
            (root/'runner.log').write_text('Logs: /not/a/reason\n')
            (root/'watchdog_tc250.json').write_text('{"status":"RUNNING"}')
            data=matrix.failure_metadata(root,250)
            self.assertEqual(data['fatal_message'],fatal)
            self.assertEqual(data['fatal_line'],254)
            self.assertEqual(data['first_failed_child'],'gem5_node0')
            self.assertEqual(data['child_exit_code'],1)
            self.assertEqual(data['failure_stage'],'fatal')
            self.assertEqual(data['watchdog_status'],'RUNNING')
            self.assertFalse(data['verify_executed'])

    def test_r2_exact_groups(self):
        items=matrix.expand(matrix.parser().parse_args([]))
        self.assertEqual(len(items),150)
        self.assertEqual(len({i['item_id'] for i in items}),150)
        self.assertEqual({g:sum(i['group']==g for i in items) for g in 'ABCDEFGH'},
                         dict(zip('ABCDEFGH',(42,48,0,12,12,24,6,6))))
        self.assertFalse(any(i['tc']==254 for i in items))
        self.assertEqual({topo:sum(i['topo']==topo for i in items)
                          for topo in ('2n1s','8n1s','2n2s')},
                         {'2n1s':72,'8n1s':66,'2n2s':12})
        self.assertTrue(all(matrix.supported(i['tc'],i['topo']) for i in items))

    def test_topology_capabilities(self):
        for tc in range(241,256):
            self.assertFalse(matrix.supported(tc,'1n1s'))
        self.assertFalse(matrix.supported(247,'2n1s'))
        self.assertFalse(matrix.supported(255,'2n1s'))
        self.assertTrue(matrix.supported(246,'2n2s'))
        self.assertTrue(matrix.supported(248,'2n2s'))
        self.assertFalse(matrix.supported(254,'8n1s'))
        self.assertEqual(matrix.expand(matrix.parser().parse_args(['--topos','1n1s'])),[])

    def test_tiny_and_rounds(self):
        args=matrix.parser().parse_args(['--topos','2n1s','--tcs','241,242','--arms','ubcc','--rounds','16'])
        items=matrix.expand(args)
        self.assertEqual(len(items),8)
        self.assertEqual({i['rounds'] for i in items},{16})
        self.assertEqual({i['arm'] for i in items},{'vanilla','optimized'})

    def test_shards_partition_without_duplicates(self):
        items=matrix.expand(matrix.parser().parse_args([]))
        shards=[[i for i in items if i['index']%7==s] for s in range(7)]
        self.assertEqual(sorted(i['index'] for s in shards for i in s),list(range(150)))

    def test_identity_stable_across_filters(self):
        full=matrix.expand(matrix.parser().parse_args([]))
        filtered=matrix.expand(matrix.parser().parse_args(['--topos','8n1s','--arms','optimized']))
        self.assertTrue({i['item_id'] for i in filtered} <= {i['item_id'] for i in full})

    def legacy_manifest(self):
        items=matrix.expand(matrix.parser().parse_args(['--rounds','200']))
        invalid=[]
        for tc in range(241,244):
            for arm in ('vanilla','optimized','ha-vi'):
                for entry in ('lse','llsc'):
                    item=dict(group='C',topo='1n1s',tc=tc,arm=arm,entry=entry,
                              threads=1,rounds=200,seed=101)
                    invalid.append(dict(item,item_id=matrix.item_id(item)))
        items=items[:90]+invalid+items[90:]
        return [dict(item,index=index) for index,item in enumerate(items)]

    def test_resume_legacy_72_pass_18_invalid_78_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            old=self.legacy_manifest()
            (root/'manifest.json').write_text(json.dumps(old))
            records=[dict(item,status='PASS',reason='verified') for item in old[:72]]
            records += [dict(item,status='FAIL') for item in old if item['group']=='C']
            (root/'results.json').write_text(json.dumps(records))
            args=matrix.parser().parse_args(['--resume',tmp])
            manifest,pending,passed,info=matrix.resume_plan(args)
            self.assertEqual((len(manifest),len(passed),len(pending)),(150,72,78))
            self.assertEqual(info['excluded_invalid'],18)
            self.assertEqual((info['failed'],info['pending']),(0,78))
            self.assertEqual({i['rounds'] for i in manifest},{200})
            self.assertEqual([i['index'] for i in manifest],
                             [i['index'] for i in old if i['group']!='C'])
            self.assertFalse({i['item_id'] for i in passed} & {i['item_id'] for i in pending})
            with tempfile.TemporaryDirectory() as target:
                proc=subprocess.run([sys.executable,str(Path(matrix.__file__)),
                                     '--resume',tmp,'--dry-run','--output',target],
                                    text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
                self.assertEqual(proc.returncode,0,proc.stderr)
                self.assertIn('matrix items=150 skipped(PASS)=72 to-run(failed+pending)=78',proc.stdout)
                self.assertIn('excluded-invalid=18',proc.stdout)
                self.assertEqual(len(json.loads((Path(target)/'pending_manifest.json').read_text())),78)
            # Carried PASS survives resume of the NEW run, even with no old logs.
            new=root/'new'
            new.mkdir()
            (new/'manifest.json').write_text(json.dumps(manifest))
            matrix.persist(new,manifest,passed)
            args.resume=new
            self.assertEqual(len(matrix.resume_plan(args)[1]),78)

    def test_resume_mixed_per_item_aggregate_and_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            items=matrix.expand(matrix.parser().parse_args(
                ['--topos','2n1s','--tcs','241','--arms','ubcc','--rounds','16','--seeds','211']))
            (root/'manifest.json').write_text(json.dumps(items))
            # Stale aggregates must not hide a durable per-item PASS.
            (root/'results.json').write_text(json.dumps([dict(items[0],status='FAIL')]))
            for index,status in enumerate(('PASS','FAIL',None)):
                folder=root/str(index)
                folder.mkdir()
                (folder/'matrix_item.json').write_text(json.dumps(items[index]))
                if status:
                    (folder/'result.json').write_text(json.dumps(
                        {'item_id':items[index]['item_id'],'status':status,'reason':'test'}))
            args=matrix.parser().parse_args(['--resume',tmp])
            manifest,pending,passed,info=matrix.resume_plan(args)
            self.assertEqual((len(manifest),len(passed),len(pending)),(4,1,3))
            self.assertEqual((info['failed'],info['pending']),(1,2))
            self.assertEqual({i['seed'] for i in manifest},{211})
            self.assertEqual({i['rounds'] for i in manifest},{16})
            self.assertEqual({i['item_id'] for i in pending},
                             {i['item_id'] for i in items[1:]})
            args.rounds=32
            with self.assertRaisesRegex(ValueError,'cannot change rounds'):
                matrix.resume_plan(args)

    def test_resume_manifest_status_only_and_filtered_shard_indices(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            old=self.legacy_manifest()
            (root/'manifest.json').write_text(json.dumps([
                dict(item,status='PASS' if item['index']%2 else 'FAIL') for item in old]))
            args=matrix.parser().parse_args(['--resume',tmp,'--topos','2n2s'])
            manifest,pending,passed,_=matrix.resume_plan(args)
            self.assertEqual((len(manifest),len(passed),len(pending)),(12,6,6))
            self.assertTrue(all(item['index']%2==0 for item in pending))

    def test_resume_missing_manifest_and_pass_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            args=matrix.parser().parse_args(['--resume',tmp,'--topos','2n1s',
                                            '--tcs','241','--arms','optimized','--rounds','16'])
            items=matrix.expand(args)
            (root/'results.json').write_text(json.dumps([dict(items[0],status='PASS')]))
            (root/'result.json').write_text(json.dumps(dict(items[0],status='FAIL')))
            pending=root/'pending'
            pending.mkdir()
            (pending/'matrix_item.json').write_text(json.dumps(items[1]))
            manifest,pending,passed,_=matrix.resume_plan(args)
            self.assertEqual((len(manifest),len(passed),len(pending)),(2,1,1))

    def test_resume_bad_metadata_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            args=matrix.parser().parse_args(['--resume',tmp])
            with self.assertRaisesRegex(ValueError,'no manifest or item records'):
                matrix.resume_plan(args)
            (Path(tmp)/'manifest.json').write_text('{')
            with self.assertRaisesRegex(ValueError,'cannot read resume metadata'):
                matrix.resume_plan(args)

    def test_resources(self):
        self.assertEqual([matrix.resources({'topo':t})['slots'] for t in ('2n1s','8n1s','2n2s')],
                         [5,17,7])
        self.assertEqual(matrix.parser().parse_args([]).slots,390)

    def test_phase1_exact_regression_gate_preserves_old_contracts(self):
        # The Phase1 runner imports the explicit 48-item gate, never expands
        # the old full M1/M2 Cartesian matrix and never changes TC255 support.
        sys.path.insert(0, str(Path(matrix.__file__).parent))
        import r2_fix_retest
        items = r2_fix_retest.gate(1000)
        self.assertEqual(len(items), 48)
        self.assertEqual(len({i['item_id'] for i in items}), 48)
        self.assertEqual({i['rounds'] for i in items}, {1000})
        self.assertTrue(all(matrix.supported(i['tc'], i['topo']) for i in items))
        for item in items:
            self.assertEqual(matrix.item_contract(item)['llsc_mode'], item['llsc_mode'])
        tc255 = [i for i in items if i['tc'] == 255]
        self.assertEqual(len(tc255), 3)
        self.assertTrue(all(i['topo'] == '8n1s' and i['llsc_mode'] == 'legacy' for i in tc255))

    def test_weighted_scheduler_jobs_slots_and_ram(self):
        for jobs,slots,ram in ((4,22,100),(2,100,100),(4,100,32),(4,7,12),(23,390,1000)):
            with self.subTest(jobs=jobs,slots=slots,ram=ram):
                args=argparse.Namespace(jobs=jobs,slots=slots,ram_gib=ram)
                topos=('2n1s','8n1s','2n2s') if slots>=17 else ('2n1s','2n2s')
                topologies=('8n1s',)*24 if jobs==23 else topos*3
                items=[dict(topo=topo,index=i) for i,topo in enumerate(topologies)]
                active=[]
                peaks=[0,0,0]
                lock=threading.Lock()
                barrier=threading.Barrier(22) if jobs==23 else None
                def fake_execute(item,*unused):
                    with lock:
                        active.append(item)
                        used_slots=sum(matrix.resources(i)['slots'] for i in active)
                        used_ram=sum(matrix.resources(i)['ram_gib'] for i in active)
                        self.assertLessEqual(len(active),jobs)
                        self.assertLessEqual(used_slots,slots)
                        self.assertLessEqual(used_ram,ram)
                        peaks[:]=[max(peaks[0],len(active)),max(peaks[1],used_slots),
                                  max(peaks[2],used_ram)]
                    if barrier and item['index']<22:
                        barrier.wait(timeout=10)
                    time.sleep(.02)
                    with lock:
                        active.remove(item)
                    return item
                with mock.patch.object(matrix,'execute',side_effect=fake_execute):
                    results=list(matrix.schedule(items,args,None,{}))
                self.assertEqual(sorted(i['index'] for i in results),list(range(len(items))))
                self.assertGreater(peaks[0],0)
                if jobs==23:
                    self.assertEqual(peaks[0],22)
                    self.assertEqual(peaks[1],374)

    def test_scheduler_impossible_budget_does_not_deadlock(self):
        args=argparse.Namespace(jobs=4,slots=16,ram_gib=100)
        with self.assertRaisesRegex(ValueError,'no pending item fits'):
            list(matrix.schedule([dict(topo='8n1s')],args,None,{}))

    def test_auto_ram_respects_cgroup_remaining_and_headroom(self):
        for cgroup in (
                {'/sys/fs/cgroup/memory.max':str(64*2**30),
                 '/sys/fs/cgroup/memory.current':str(32*2**30)},
                {'/sys/fs/cgroup/memory/memory.limit_in_bytes':str(48*2**30),
                 '/sys/fs/cgroup/memory/memory.usage_in_bytes':str(16*2**30)}):
            data=dict(cgroup,**{'/proc/meminfo':'MemAvailable: 104857600 kB\n'})
            def fake_read(path,*unused):
                if str(path) not in data:
                    raise FileNotFoundError(str(path))
                return data[str(path)]
            with mock.patch.object(matrix.Path,'read_text',fake_read):
                self.assertEqual(matrix.available_ram_gib(),25)

    def test_cli_resume_no_pass_reexecution_or_binary_requirement(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/'source'
            source.mkdir()
            item=matrix.expand(matrix.parser().parse_args([]))[0]
            (source/'manifest.json').write_text(json.dumps([dict(item,status='PASS',reason='ok')]))
            output=root/'output'
            command=[sys.executable,str(Path(matrix.__file__)),
                     '--resume',str(source),'--output',str(output),
                     '--gem5-bin',str(root/'missing-binary')]
            proc=subprocess.run(command,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertIn('skipped(PASS)=1 to-run(failed+pending)=0',proc.stdout)
            self.assertEqual(list(output.glob('*/matrix_item.json')),[])
            summary=json.loads((output/'summary.json').read_text())
            self.assertEqual(summary['counts'],{'PASS':1,'FAIL':0})
            proc=subprocess.run(command,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            self.assertEqual(proc.returncode,2)
            self.assertIn('new/empty',proc.stderr)

    def test_resume_inherits_rounds_despite_environment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            source=root/'source'
            source.mkdir()
            item=matrix.expand(matrix.parser().parse_args(['--rounds','200']))[0]
            (source/'manifest.json').write_text(json.dumps([item]))
            output=root/'output'
            with mock.patch.dict(matrix.os.environ,{'EP_SE_TEST_ROUNDS':'16'}):
                proc=subprocess.run([sys.executable,str(Path(matrix.__file__)),
                                     '--resume',str(source),'--dry-run','--output',str(output)],
                                    text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
            self.assertEqual(proc.returncode,0,proc.stderr)
            self.assertEqual(json.loads((output/'pending_manifest.json').read_text())[0]['rounds'],200)

    def test_invalid_selections(self):
        for value in ('ubcc,nope','ubcc,ubcc'):
            with self.assertRaises((ValueError,argparse.ArgumentTypeError)):
                matrix.expand(matrix.parser().parse_args(['--arms',value]))
        self.assertEqual(matrix.selection('241..243'),['241','242','243'])

    def test_timeout_kills_independent_process_group(self):
        child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'],
                               start_new_session=True)
        started=time.monotonic()
        matrix.stop_group(child)
        self.assertLess(time.monotonic()-started,12)
        self.assertIsNotNone(child.poll())

    def test_results_include_failure_set_and_csv(self):
        with tempfile.TemporaryDirectory() as tmp:
            item=dict(index=0,item_id='case',status='FAIL',reason='deadline',exit_code=124)
            result=matrix.persist(Path(tmp),[item],[item])
            self.assertEqual(result['counts'],{'PASS':0,'FAIL':1})
            self.assertEqual(result['failing_set'],[{'item_id':'case','reason':'deadline'}])
            self.assertIn('deadline',(Path(tmp)/'results.csv').read_text())


if __name__=='__main__':
    unittest.main()
