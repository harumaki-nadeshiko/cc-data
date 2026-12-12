#!/usr/bin/env python3
"""Independent E2E verification script.

Reads per-node simout files (+ optional ubio fault logs), aggregates them, and
applies the same per-TC verify functions defined in tests/e2e/test_e2e.py.
TC250 uses the strict SE result verifier: 100000+ rounds, zero successful
SCs, zero value errors, and complete participant metadata/completion markers.
TC251/252/255 additionally require Sequencer LL-to-SC invalidation evidence.

usage:
    python3 tests/e2e/verify.py --tc <N> --simout f1 [f2 ...]
                                 [--fault-log g1 ...]

Output:
    Prints progress lines and a final sentinel line
        >>> TC<N> PASSED <<<   or   >>> TC<N> FAILED <<<
    Exit code 0 on PASS, non-zero on FAIL.

Caller (wrapper shell) reads the sentinel line and/or exit code to decide
PASSED/FAILED.
"""
import sys, os, argparse
import re
import json
import resource
import time
import sqlite3
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'scripts'))
import bounded_logs

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from test_e2e import (
    verify_testcase,
    parse_read_vals,
)

ORDER_EVIDENCE = re.compile(r'\[([A-Z0-9_-]+)\]')
COMMON_ORDER_TAGS = {'ORDER-LAUNCH', 'ORDER-MANIFEST', 'ORDER-META', 'ORDER-ROLE',
    'ORDER-RESULT', 'ORDER_ROUND_DONE', 'UBCC-STATE', 'HOME-STATE', 'CPU-STATE',
    'EP-STATE', 'NODE-STATE', 'PHASE'}
COMMON_ORDER_TAGS |= {'ORDER-INJECT', 'RESOURCE-RESULT'}
COMMON_ORDER_TAGS |= {'ORDER-STREAM', 'ORDER-EVIDENCE'}
TC_ORDER_TAGS = {
    254: {'ORDER-MONITOR', 'ORDER-MONITOR-B', 'ORDER-COLD', 'LLSC-CAUSE', 'MONITOR-LIFECYCLE',
          'PROCESS-MANIFEST-INSTANTIATED', 'PROCESS-MANIFEST-FINAL', 'E2E-CPU-SWITCH', 'ORDER-CONTROL'},
    260: {'ORDER-FENCE', 'ORDER-ACCESS', 'ORDER-OBLIGATION'},
    261: {'ORDER-STORE', 'ORDER-OBSERVE', 'ORDER-STORE-FINAL', 'ORDER-STORE-COVERAGE'},
    262: {'ORDER-QUEUE'}, 263: {'ORDER-RELAY'},
    264: {'ORDER-FENCE', 'ORDER-ACCESS', 'ORDER-OBLIGATION', 'ORDER-SCOPE', 'ORDER-CPU-PRECHECK',
          'PROCESS-MANIFEST-INSTANTIATED', 'PROCESS-MANIFEST-FINAL', 'E2E-CPU-SWITCH', 'ORDER-CONTROL'}}
LITMUS_TAGS = {'LITMUS-RESULT', 'LITMUS_ITERATION_DONE', 'ORDER-ADDRESS'}


def order_evidence(line, tc):
    tags = TC_ORDER_TAGS.get(tc, LITMUS_TAGS)
    return any(tag in COMMON_ORDER_TAGS or tag in tags for tag in ORDER_EVIDENCE.findall(line))


def selected_lines(stream, tc):
    """Retain every strict-checker input, not unrelated multi-million-line debug."""
    for line in stream:
        if not (tc == 254 or 256 <= tc <= 264) or order_evidence(line, tc):
            yield line.rstrip('\n')


def main():
    p = argparse.ArgumentParser(description="E2E single-TC verifier (aggregated)")
    p.add_argument("--tc", type=int, required=True)
    p.add_argument("--simout", nargs="+", default=[],
                   help="per-node simout files to aggregate")
    p.add_argument("--fault-log", nargs="*", default=[],
                   help="ubio stdout logs containing mirrored UBFAULT events")
    p.add_argument("--fault-rules", default="",
                   help="exact semicolon-separated UBIO rules used by this run")
    p.add_argument('--max-rss-mib', type=int,
                   default=int(os.environ.get('EP_CHECKER_MAX_RSS_MIB', '768')),
                    help='hard AS envelope in MiB (also bounds RSS), default 768')
    p.add_argument('--full-history', action='store_true',
                   help='reference verifier: retain previous complete-history implementation')
    p.add_argument('--stream-output', type=Path,
                   help='real-disk streaming progress/results directory (TC260/264)')
    args = p.parse_args()
    if args.fault_rules:
        os.environ["E2E_EFFECTIVE_FAULT_RULES"] = args.fault_rules

    if args.tc == 254 or 256 <= args.tc <= 264:
        from memory_order_verify import verify
        from closed_evidence import ToolingError, progress, memory_limit
        started = time.monotonic()
        # A hard address-space envelope turns allocator exhaustion into the
        # tooling exception path before the OS/container OOM killer is needed.
        os.environ['EP_CHECKER_MAX_RSS_MIB'] = str(args.max_rss_mib)
        limit = memory_limit(args.max_rss_mib)
        progress('start', 0)
        paths = [Path(p) for p in dict.fromkeys(args.simout + args.fault_log)]
        missing = [p for p in args.simout if not Path(p).is_file()]
        if args.tc in (260, 264) and not args.full_history and not missing:
            from check_streaming_order import check
            import tempfile
            from closed_evidence import disk_directory
            try:
                if args.stream_output:
                    stats = check(args.tc, paths, args.stream_output, args.max_rss_mib)
                else:
                    with tempfile.TemporaryDirectory(prefix='stream-verifier-', dir=disk_directory(
                            os.environ.get('EP_CHECKER_SCRATCH_ROOT'))) as tmp:
                        stats = check(args.tc, paths, Path(tmp), args.max_rss_mib)
                if os.environ.get('EP_CHECKER_STATS'):
                    Path(os.environ['EP_CHECKER_STATS']).write_text(json.dumps(dict(stats,
                        vm_hwm_kib=round(stats['peak_RSS_MiB'] * 1024))))
                print('  ' + stats['verdict'] + ': ' + stats['message'], flush=True)
                if stats['verdict'] == 'ERROR(tooling)':
                    return 2
                print('>>> TC%d %s <<<' % (args.tc, 'PASSED' if stats['verdict'] == 'PASS' else 'FAILED'), flush=True)
                return 0 if stats['verdict'] == 'PASS' else 1
            except (ToolingError, MemoryError, sqlite3.Error, OSError, EOFError) as error:
                print('ERROR(tooling): %s; inconclusive' % error, flush=True)
                return 2
        def evidence():
            for path in paths:
                if path.is_file():
                    # Preserve Record.truncated; str.rstrip() would silently
                    # discard its authoritative physical-line metadata.
                    for line in bounded_logs.lines(path):
                        if order_evidence(line, args.tc):
                            yield line
        if missing:
            passed, msg, failures = False, 'missing simout files: ' + str(missing), []
        else:
            try:
                passed, msg, failures = verify(args.tc, evidence())
            except (ToolingError, MemoryError, sqlite3.Error, OSError, EOFError) as error:
                try:
                    print('ERROR(tooling): %s; inconclusive' % error, flush=True)
                except OSError:
                    pass  # A full output disk must still return tooling code 2.
                return 2
        if os.environ.get('EP_CHECKER_STATS'):
            Path(os.environ['EP_CHECKER_STATS']).write_text(json.dumps(dict(
                elapsed_sec=time.monotonic() - started,
                peak_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                max_as_bytes=limit,
                vm_hwm_kib=int(re.search(r'^VmHWM:\s+(\d+)',
                    Path('/proc/self/status').read_text(), re.M)[1]))))
        progress('finished', 1)
        print('  ' + msg, flush=True)
        for failure in failures:
            print('    MISMATCH: ' + failure['raw'], flush=True)
        print('>>> TC%d %s <<<' % (args.tc, 'PASSED' if passed else 'FAILED'), flush=True)
        return 0 if passed else 1

    raw_lines = []
    found = 0
    for path in args.simout:
        if os.path.exists(path):
            found += 1
            with open(path) as f:
                raw_lines.extend(selected_lines(f, args.tc))
    expected = len(args.simout)

    for path in dict.fromkeys(args.fault_log):
        if os.path.exists(path):
            with __import__('contextlib').nullcontext(bounded_logs.lines(Path(path))) as f:
                for line in f:
                    if (args.tc == 254 or 256 <= args.tc <= 264) and not order_evidence(line, args.tc):
                        continue
                    if (args.tc == 254 or 256 <= args.tc <= 264 or
                        "[UBFAULT-TRIGGER]" in line or
                        "[ATOMIC" in line or "[M1-" in line or
                        "[UBFAULT-DELIVER]" in line or
                        "[ResidentDirStats]" in line or
                        "[UBCC-STATS]" in line or
                        "[UBCC-STATE]" in line or
                        "[UBCC-NAIVE-EVICT]" in line or
                        "[UBCC-NAIVE-EVICT-DONE]" in line or
                        "[UBCC-NAIVE-DIRTY-RECALL-PAYLOAD]" in line or
                        "[UBIO-POLICY]" in line or
                         "[RUNNER-MANIFEST]" in line or
                         "HA_PROFILE=" in line or
                         "UBIO-HA-MANIFEST" in line or
                         "HA-SLICC-GATE" in line or
                         "[SE-" in line or
                         "[LLSC-" in line or
                         "RecallResp" in line or
                         "BATCH-RS" in line or
                        "SILENT" in line or
                        "C4" in line or
                        "DIRECT-FWD" in line or
                        "RESIDENT-WAITER" in line or
                        "RESIDENT-BACKSTORE-KNOWN" in line or
                        "RESIDENT-SPILL-START" in line or
                        "RESIDENT-SPILL-DONE" in line or
                        "UBCC-SPILL-DIRTY-PERSIST" in line or
                        "RESIDENT-FILL-ISSUED" in line or
                        "RESIDENT-FILL-DONE" in line or
                        "RESIDENT-MISS" in line or
                        "RESIDENT-REPLAY" in line or
                        "UBCC-UPGRADE-COMMIT" in line or
                        "upgrade committed" in line or
                        "UBCC-OUTER-REQ" in line or
                        "UBCC-WB-REQ" in line or
                        "UBCC-UPGRADE" in line or
                        "UBCC-CLEAR" in line or
                        "WB-DATA-PERSIST" in line or
                        "BACKSTORE-WRITE" in line or
                        "BACKSTORE-READ" in line or
                        "EvictReq" in line or
                        "UBCC-SHARED-RELEASE" in line or
                        "RESIDENT-WAITER-UPGRADE-DROP-NOT-SHARER" in line):
                        raw_lines.append(line.rstrip("\n"))

    print(f"[verify] TC{args.tc}: aggregated {found}/{expected} simout files, "
          f"{len(raw_lines)} lines", flush=True)

    if found != expected:
        msg = (f"TC{args.tc} FAILED: missing simout files ({found}/{expected})")
        print(f"  {msg}", flush=True)
        print(f">>> TC{args.tc} FAILED <<<", flush=True)
        sys.exit(1)

    reads = parse_read_vals(raw_lines)

    # ── Phase A1: Naive-policy configuration validation for TC131-134 ──
    # When UBCC_POLICY=naive is selected (detected from [UBIO-POLICY] or
    # [RUNNER-MANIFEST] markers), the run must NOT produce any spill or
    # backstore activity.  Fail early if forbidden markers are found.
    if args.tc in (131, 132, 133, 134):
        is_naive = any("[UBIO-POLICY] effective=naive" in line
                       for line in raw_lines)
        if not is_naive:
            is_naive = any("[RUNNER-MANIFEST]" in line and "policy=naive" in line
                           for line in raw_lines)
        if is_naive:
            forbidden = []
            for line in raw_lines:
                if "BACKSTORE-WRITE" in line:
                    forbidden.append(("BACKSTORE-WRITE", line))
                elif "BACKSTORE-READ" in line:
                    forbidden.append(("BACKSTORE-READ", line))
                elif "RESIDENT-SPILL-" in line:
                    forbidden.append(("RESIDENT-SPILL-", line))
                elif "[UBCC-STATS]" in line and '"backstoreIndex"' in line:
                    # Extract backstoreIndex value; nonzero is forbidden
                    import re as _re
                    m = _re.search(r'"backstoreIndex":(\d+)', line)
                    if m and int(m.group(1)) != 0:
                        forbidden.append(("nonzero backstoreIndex", line))
            if forbidden:
                msg = (f"TC{args.tc} FAILED: naive-policy invariant violation "
                       f"({len(forbidden)} occurrences): " +
                       ", ".join(kind for kind, _ in forbidden[:5]))
                print(f"  {msg}", flush=True)
                for kind, line in forbidden[:5]:
                    print(f"    FORBIDDEN [{kind}]: {line[:120]}", flush=True)
                print(f">>> TC{args.tc} FAILED <<<", flush=True)
                sys.exit(1)

    if args.tc == 254 or 256 <= args.tc <= 264:
        from memory_order_verify import verify
        passed, msg, failures = verify(args.tc, raw_lines)
    else:
        passed, msg, failures = verify_testcase(args.tc, reads, raw_lines)
    print(f"  {msg}", flush=True)
    for f in failures:
        print(f"    MISMATCH: {f['raw']}", flush=True)
    if passed:
        print(f">>> TC{args.tc} PASSED <<<", flush=True)
        sys.exit(0)
    else:
        print(f">>> TC{args.tc} FAILED <<<", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    sys.exit(main())
