#!/usr/bin/env python3
"""Docker-only equivalence against an unmodified, separately saved checker.

The original directory must contain the pre-optimization closed_evidence.py and
memory_order_verify.py. Neither implementation is replaced by a verdict stub.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--original-dir', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    p.add_argument('--golden-run', type=Path, help='closed actual run with its original verifier PASS receipt')
    args = p.parse_args()
    assert Path('/.dockerenv').exists(), 'Docker required'
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests/e2e'))
    import memory_order_verify as optimized
    import closed_evidence
    from test_memory_order_verify import fence_trace
    from test_closed_evidence import disk_trace
    def load(name, path, source_location=None):
        spec = importlib.util.spec_from_file_location(name, path)
        module = importlib.util.module_from_spec(spec)
        # Keep the original source byte-for-byte, with its original resource
        # lookup location (litmus tables are not beside the saved snapshot).
        if source_location:
            module.__file__ = str(source_location)
            exec(compile(path.read_bytes(), str(path), 'exec'), module.__dict__)
        else:
            spec.loader.exec_module(module)
        return module
    original_graph = load('_original_closed', args.original_dir / 'closed_evidence.py')
    sys.modules['closed_evidence'] = original_graph
    original = load('_original_order', args.original_dir / 'memory_order_verify.py', optimized.__file__)
    sys.modules['closed_evidence'] = closed_evidence
    rows = []
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        os.environ['EP_CHECKER_CYCLE'] = str(Path(tmp) / 'cycle.jsonl')
        os.environ['EP_CHECKER_SCRATCH_ROOT'] = tmp
        for scope in (False, True):
            for fault in ('golden', 'proof', 'accesses', 'pending', 'late-child', 'missing-return', 'same-time'):
                t = fence_trace(scope)
                if fault == 'proof':
                    t.records['ORDER-OBLIGATION'][1]['proof'] = 'SendOnly'
                elif fault == 'accesses':
                    t.records['ORDER-FENCE'][1]['accesses'] = 'none'
                elif fault == 'pending':
                    t.records['ORDER-FENCE'][2]['pending'] = '1'
                elif fault == 'late-child':
                    t.records['ORDER-OBLIGATION'][1]['tick'] = '11'
                elif fault == 'missing-return':
                    t.records['ORDER-FENCE'] = [e for e in t.records['ORDER-FENCE'] if e['phase'] != 'RETURN']
                elif fault == 'same-time':
                    t.records['ORDER-FENCE'][2].update(tick='4', eventSeq='4')
                outcomes = []
                for checker in (original, optimized):
                    trace = disk_trace(t)
                    try:
                        checker.check_fence_history(trace, scope)
                        outcomes.append('PASS')
                    except (ValueError, KeyError) as error:
                        outcomes.append('FAIL')
                    finally:
                        trace.close()
                assert outcomes[0] == outcomes[1], (scope, fault, outcomes)
                assert outcomes[0] == ('PASS' if fault == 'golden' else 'FAIL')
                rows.append(dict(scope=scope, fault=fault, original=outcomes[0], optimized=outcomes[1]))
    args.output.write_text(json.dumps(dict(status='PASS', cases=rows), indent=2))
    print(json.dumps(dict(status='PASS', comparisons=len(rows))))
    if args.golden_run:
        import gzip
        import time
        import bounded_logs
        from verify import order_evidence
        from zstd_archive import transform
        root = args.golden_run
        config = json.loads(next(root.glob('order_manifest_tc*.json')).read_text())
        tc = config['tc']
        prior_log = (root / ('verify_tc%d.log' % tc)).read_text()
        assert '>>> TC%d PASSED <<<' % tc in prior_log, prior_log
        with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
            tmp = Path(tmp)
            os.environ['EP_CHECKER_SCRATCH_ROOT'] = str(tmp)
            os.environ['TMPDIR'] = str(tmp)
            sources = []
            for node in range(config['nodes']):
                path = root / ('simout_tc%d_node%d.log' % (tc, node))
                if not path.exists():
                    target = tmp / path.name
                    with path.with_name(path.name + '.zst').open('rb') as src, target.open('wb') as dst:
                        transform(src, dst, True)
                    path = target
                sources.append(path)
            sources += sorted(root.rglob('*.oev.gz'))
            def logs():
                yield '[ORDER-LAUNCH] ' + ' '.join('%s=%s' % (k, v) for k, v in config.items())
                for path in sources:
                    for line in bounded_logs.lines(path):
                        if order_evidence(line, tc):
                            yield line
            start = time.monotonic()
            verdict = optimized.verify(tc, logs())
            assert verdict[0], verdict
            data = json.loads(args.output.read_text())
            data['golden_run'] = dict(path=str(root), original='PASS', optimized='PASS',
                original_receipt=prior_log, checker_time_s=time.monotonic() - start)
            args.output.write_text(json.dumps(data, indent=2))
            print(json.dumps(data['golden_run']))


if __name__ == '__main__':
    main()
