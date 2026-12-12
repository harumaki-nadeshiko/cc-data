"""Docker-only decode activity, genuine hangs and stop-policy regressions."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
from checker_watchdog import CheckerWatchdog, termination_kind
import run_phase1_wrapup_matrix as matrix
from test_streaming_order import native
from test_memory_order_verify import fence_trace


class CheckerProgressTests(unittest.TestCase):
    def test_slow_initial_read_renews_both_progress_paths_before_events(self):
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as directory:
            root = Path(directory)
            seed = root / 'seed'
            seed.mkdir()
            self.assertEqual(native(fence_trace(True), seed)['verdict'], 'PASS')
            out = root / 'streaming'
            out.mkdir()
            scratch = out / 'scratch'
            scratch.mkdir()
            fifo = root / 'slow.log'
            os.mkfifo(fifo)
            def writer():
                with fifo.open('wb', buffering=0) as stream:
                    for _ in range(80):
                        stream.write((b'x' * 1023 + b'\n') * 128)
                        time.sleep(.05)
            thread = threading.Thread(target=writer)
            thread.start()
            cmd = [str(ROOT / 'build/streaming_order_checker'), '--tc', '264',
                   '--scratch', str(scratch), '--metadata', str(out / 'metadata.log'),
                   '--result', str(out / 'native.json'), '--nodes', '2', '--sockets', '1',
                   '--threads', '1', '--rounds', '1', '--domain', 'split-ISH',
                   '--variant', 'split-ISH', '--max-rss-mib', '96',
                   '--file', str(fifo), '-', '0', '--file', str(seed / 'input.log'), '-', '0']
            started = time.monotonic()
            env = dict(os.environ, EP_CHECKER_PROGRESS=str(root / 'checker-progress.json'))
            watch = CheckerWatchdog(root, 1.5, 1.5)
            samples = []
            proc = subprocess.Popen(cmd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            try:
                while proc.poll() is None:
                    watch.observe()
                    self.assertGreater(watch.remaining(time.monotonic(), started), 0)
                    path = root / 'checker-progress.json'
                    if path.exists():
                        samples.append(json.loads(path.read_text()))
                    time.sleep(.05)
                text = proc.communicate()[0].decode()
                self.assertEqual(proc.returncode, 0, text)
            finally:
                if proc.poll() is None:
                    subprocess.run(['ps', '-eo', 'pid,args'], stdout=subprocess.PIPE, check=True)
                    os.kill(proc.pid, signal.SIGKILL)
                    proc.wait()
                    subprocess.run(['ps', '-eo', 'pid,args'], stdout=subprocess.PIPE, check=True)
                thread.join(10)
            decode = [r for r in samples if r['phase'] == 'streaming-decode' and r['events'] == 0]
            self.assertGreater(len({r['decoded_bytes'] for r in decode}), 2)
            self.assertGreater(max(r['decoded_bytes'] for r in decode), 4 * 2**20)
            self.assertEqual(json.loads((out / 'progress.json').read_text()),
                             json.loads((root / 'checker-progress.json').read_text()))

    def test_decode_has_separate_finite_inactivity_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            path = root / 'checker-progress.json'
            path.write_text(json.dumps(dict(phase='streaming-decode', monotonic=10, count=999)))
            watch = CheckerWatchdog(root, 3, 12)
            watch.observe(now=10)
            self.assertEqual(watch.remaining(20, 0), 2)
            self.assertEqual(watch.remaining(22, 0), 0)  # large count cannot renew a hang
            path.write_text(json.dumps(dict(phase='streaming-process', monotonic=23, count=1000)))
            watch.observe(now=23)
            self.assertEqual(watch.remaining(26, 0), 0)

    def test_real_io_renews_stale_receipt_but_sleep_does_not(self):
        with tempfile.TemporaryDirectory() as directory:
            watch = CheckerWatchdog(directory, 3, 3)
            base = Path('/proc/123')
            state = dict(io='rchar: 1\nwchar: 0\nread_bytes: 0\nwrite_bytes: 0\n')
            def read(path, *args, **kwargs):
                if path == base / 'stat':
                    return '123 (checker) S ' + ' '.join(['0'] * 18 + ['99'])
                if path == base / 'io':
                    return state['io']
                raise FileNotFoundError
            with mock.patch.object(Path, 'read_text', read):
                watch.observe(now=10, pids=[123])
                state['io'] = state['io'].replace('rchar: 1', 'rchar: 100')
                watch.observe(now=12, pids=[123])
                self.assertEqual(watch.remaining(14, 10), 1)
                watch.observe(now=15, pids=[123])
                self.assertEqual(watch.remaining(15, 10), 0)

    def test_supervisor_waits_for_working_checker_on_campaign_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            checker = out / 'verify.py'
            checker.write_text('import time, pathlib\n'
                               'for i in range(25):\n'
                               ' pathlib.Path(__file__).with_suffix(".work").write_text(str(i))\n'
                               ' time.sleep(.1)\n')
            proc = subprocess.Popen([sys.executable, str(ROOT / 'scripts/run_supervisor.py'),
                                     '--output', str(out), '--', sys.executable, str(checker)])
            try:
                deadline = time.monotonic() + 5
                while not checker.with_suffix('.work').exists() and time.monotonic() < deadline:
                    time.sleep(.05)
                subprocess.run(['ps', '-eo', 'pid,args'], stdout=subprocess.PIPE, check=True)
                os.kill(proc.pid, signal.SIGUSR1)
                self.assertEqual(proc.wait(timeout=10), 0)
                events = [json.loads(s) for s in (out / 'supervisor-receipts.jsonl').read_text().splitlines()]
                self.assertFalse(any(e['event'] == 'signal_sent' for e in events))
                self.assertEqual(checker.with_suffix('.work').read_text(), '24')
            finally:
                if proc.poll() is None:
                    matrix.stop_process(proc, out)

    def test_frontend_proc_polling_cannot_hide_stalled_native(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'checker-pid.json').write_text('{"pid":123}')
            watch = CheckerWatchdog(root, 3, 3)
            real_read = Path.read_text
            def read(path, *args, **kwargs):
                if str(path).startswith('/proc/456/'):
                    self.fail('frontend I/O must not renew native checker deadline')
                if path == Path('/proc/123/stat'):
                    return '123 (checker) S ' + ' '.join(['0'] * 18 + ['99'])
                if path == Path('/proc/123/io'):
                    return 'rchar: 1\nwchar: 0\nread_bytes: 0\nwrite_bytes: 0\n'
                return real_read(path, *args, **kwargs)
            with mock.patch.object(Path, 'read_text', read):
                watch.observe(now=10, pids=[456])
                watch.observe(now=13, pids=[456])
            self.assertEqual(watch.remaining(13, 10), 0)

    def test_supervisor_terminates_genuine_no_io_checker(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            checker = out / 'verify.py'
            checker.write_text('import time\ntime.sleep(100)\n')
            env = dict(os.environ, EP_CHECKER_STALL_SEC='.3', EP_CHECKER_DECODE_STALL_SEC='.3')
            proc = subprocess.Popen([sys.executable, str(ROOT / 'scripts/run_supervisor.py'),
                                     '--output', str(out), '--', sys.executable, str(checker)], env=env)
            try:
                time.sleep(.4)
                subprocess.run(['ps', '-eo', 'pid,args'], stdout=subprocess.PIPE, check=True)
                os.kill(proc.pid, signal.SIGUSR1)
                self.assertEqual(proc.wait(timeout=10), 143)
                events = [json.loads(s) for s in (out / 'supervisor-receipts.jsonl').read_text().splitlines()]
                self.assertTrue(any(e['event'] == 'signal_sent' for e in events))
            finally:
                if proc.poll() is None:
                    matrix.stop_process(proc, out)

    def test_external_term_is_not_a_crash(self):
        self.assertEqual(termination_kind(-signal.SIGTERM), 'terminated-externally')
        self.assertEqual(termination_kind(143), 'terminated-externally')
        self.assertEqual(termination_kind(-signal.SIGSEGV), 'crashed')

    def test_frontend_reports_external_termination_and_rejects_old_result(self):
        from check_streaming_order import check
        from closed_evidence import ToolingError
        with tempfile.TemporaryDirectory(dir=os.environ.get('TMPDIR')) as directory:
            root = Path(directory)
            binary = root / 'terminated'
            binary.write_text('#!/usr/bin/python3\nimport os,signal\nos.kill(os.getpid(),signal.SIGTERM)\n')
            binary.chmod(0o755)
            source = root / 'input.log'
            source.write_text('unrelated\n')
            out = root / 'out'
            out.mkdir()
            (out / 'native.json').write_text('{"verdict":"PASS"}')
            config = dict(nodes=2, sockets=1, threads=1, rounds=1, domain='split-ISH', variant='split-ISH')
            with self.assertRaisesRegex(ToolingError, 'terminated-externally'):
                check(264, [source], out, 96, config, binary=binary)
            self.assertFalse((out / 'native.json').exists())
            termination = json.loads((out / 'checker-termination.json').read_text())
            self.assertEqual(termination['kind'], 'terminated-externally')
            self.assertEqual(termination['returncode'], -signal.SIGTERM)

    def test_campaign_safe_stop_waits_for_live_checker(self):
        from run_tc264_truncated_rerun import safe_stop
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checker = root / 'verify.py'
            done = root / 'done'
            checker.write_text('import time,pathlib\n'
                               'time.sleep(.7)\n'
                               'pathlib.Path(__file__).with_name("done").write_text("ok")\n')
            proc = subprocess.Popen([sys.executable, str(checker)])
            try:
                events = safe_stop([proc.pid], root / 'campaign-graceful-stop.log')
                self.assertEqual(proc.wait(), 0)
                self.assertEqual(done.read_text(), 'ok')
                self.assertEqual(events, [])
            finally:
                if proc.poll() is None:
                    subprocess.run(['ps', '-eo', 'pid,args'], stdout=subprocess.PIPE, check=True)
                    os.kill(proc.pid, signal.SIGKILL)
                    proc.wait()
                    subprocess.run(['ps', '-eo', 'pid,args'], stdout=subprocess.PIPE, check=True)

    def test_campaign_safe_stop_terminates_no_progress_checker(self):
        from run_tc264_truncated_rerun import safe_stop
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checker = root / 'verify.py'
            checker.write_text('import time\ntime.sleep(100)\n')
            proc = subprocess.Popen([sys.executable, str(checker)])
            try:
                with mock.patch.dict(os.environ, EP_CHECKER_STALL_SEC='.3', EP_CHECKER_DECODE_STALL_SEC='.3'):
                    events = safe_stop([proc.pid], root / 'campaign-graceful-stop.log')
                self.assertEqual(proc.wait(), -signal.SIGTERM)
                self.assertEqual([e['pid'] for e in events], [proc.pid])
                self.assertIn('checker-genuine-stall', (root / 'campaign-graceful-stop.log').read_text())
            finally:
                if proc.poll() is None:
                    subprocess.run(['ps', '-eo', 'pid,args'], stdout=subprocess.PIPE, check=True)
                    os.kill(proc.pid, signal.SIGKILL)
                    proc.wait()
                    subprocess.run(['ps', '-eo', 'pid,args'], stdout=subprocess.PIPE, check=True)


if __name__ == '__main__':
    assert Path('/.dockerenv').exists(), 'Docker required'
    unittest.main()
