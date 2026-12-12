"""Docker-only resource/evidence/supervisor regression gates."""
import gzip
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import bounded_logs
import run_phase1_wrapup_matrix as matrix
from protocol_watchdog import Progress, LogReader
from memory_order_verify import Trace
from test_memory_order_verify import litmus_fixture


class ResourceTests(unittest.TestCase):
    def test_lossless_stream_and_incomplete_footer(self):
        text = ('[ORDER-ACCESS] session=1 node=0 cpu=0 contextGeneration=2 orderSeq=3 '
                'kind=store home=1:0 targetNode=1 line=64 acquire=0 children=6:0:65535:0:3 '
                'tick=10 eventSeq=8\n')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'order-node0.oev.gz'
            path.write_bytes(gzip.compress(text.encode()))
            self.assertEqual(''.join(str(e) + '\n' for e in bounded_logs.lines(path)), text)
            reader = LogReader(lambda: [path], Progress(0))
            reader.drain()
            path.write_bytes(gzip.compress(text.encode())[:-8])
            reader = LogReader(lambda: [path], Progress(0))
            with self.assertRaisesRegex(ValueError, 'checksum-missing'):
                reader.drain()

    def test_trace_accepts_one_shot_stream_without_raw_copies(self):
        config, lines = litmus_fixture(256, (0, 0))
        trace = Trace(256, iter(lines))
        self.assertEqual(len(trace.get('LITMUS-RESULT')), 1)
        self.assertFalse(any('[LITMUS-RESULT]' in e for e in trace.lines))
        self.assertEqual(list(trace.get('LITMUS-RESULT')), list(trace.get('LITMUS-RESULT')))

    def test_budgets_and_original_failure_before_cleanup(self):
        item = dict(timeout_sec=10, simulation_timeout_sec=10,
                    observation_timeout_sec=4, checker_timeout_sec=3, checker_tooling_stall_sec=3)
        clock = matrix.StageBudget(0, item)
        self.assertEqual(clock.remaining(10), (0, 'SIMULATION_TIMEOUT'))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'stage_receipts.jsonl'
            path.write_text(json.dumps(dict(phase='checker_begin', monotonic=9)) + '\n')
            clock.observe(path)
            self.assertEqual(clock.remaining(12), (0, 'ERROR(tooling): checker progress stalled; inconclusive'))
            clock.checker_progress = 12
            self.assertEqual(clock.remaining(14)[0], 1)

    def test_supervisor_adopts_grandchild_and_preserves_bystander(self):
        root = Path(__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp)
            child = "import subprocess,time,signal; signal.signal(signal.SIGTERM,signal.SIG_IGN); subprocess.Popen(['sleep','300']); time.sleep(300)"
            bystander = subprocess.Popen(['sleep', '300'])
            proc = subprocess.Popen([sys.executable, str(root / 'scripts/run_supervisor.py'),
                '--output', tmp, '--', sys.executable, '-c', child], start_new_session=True)
            try:
                time.sleep(.5)
                output.joinpath('primary-failure.json').write_text('{"reason":"CHECKER_TIMEOUT"}')
                result = matrix.stop_process(proc, output)
                self.assertEqual(result['remaining_pids'], [])
                self.assertIsNone(bystander.poll())
                receipts = [json.loads(e) for e in output.joinpath('supervisor-receipts.jsonl').read_text().splitlines()]
                self.assertTrue(any(e['event'] == 'reaped' for e in receipts))
                self.assertEqual(json.loads(output.joinpath('primary-failure.json').read_text())['reason'], 'CHECKER_TIMEOUT')
            finally:
                subprocess.run(['ps', '-eo', 'pid,args'], stdout=subprocess.PIPE, check=True)
                for process in (proc, bystander):
                    if process.poll() is None: os.kill(process.pid, signal.SIGKILL)
                    process.wait()
                subprocess.run(['ps', '-eo', 'pid,args'], stdout=subprocess.PIPE, check=True)
