import json
from pathlib import Path
import tempfile
import unittest

from marker_analysis import collect_run


class MarkerAnalysisTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.out=Path(self.tmp.name)
        (self.out/'node0').mkdir()
        names=['sim_start','init_end','load_end','run_begin','txn','txn',
               'run_end','exit','guest_exit','drain_begin','drain_end']
        commits=[0,0,0,0,1,2,2,2,None,None,None]
        self.rows=[dict(phase=p,commits=c,tick=i*100000000,wall_seconds=i,
                       committed_insts=i*10,chi_queue_enqueues=i*2,syscall_calls=i)
                   for i,(p,c) in enumerate(zip(names,commits))]

    def tearDown(self):
        self.tmp.cleanup()

    def collect(self):
        (self.out/'node0/phase_stats.jsonl').write_text(''.join(json.dumps(r)+'\n' for r in self.rows))
        return collect_run(self.out,1,2)['valid']

    def test_valid_and_device_boundary(self):
        (self.out/'gem5-0-device.jsonl').write_text(json.dumps(dict(
            complete='400000000',op='fdatasync',result='0'))+'\n')
        self.assertTrue(self.collect())
        d=json.loads((self.out/'phase_summary.json').read_text())
        interval=d['nodes']['0']['intervals'][3]
        self.assertEqual(interval['fsync'],1)
        self.assertEqual(interval['committed_insts'],10)

    def test_missing_commit(self):
        del self.rows[4]
        self.assertFalse(self.collect())

    def test_wrong_phase_order(self):
        self.rows[1],self.rows[2]=self.rows[2],self.rows[1]
        self.assertFalse(self.collect())

    def test_instruction_counter_regression(self):
        self.rows[5]['committed_insts']=0
        self.assertFalse(self.collect())


if __name__=='__main__': unittest.main()
