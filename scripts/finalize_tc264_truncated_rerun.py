#!/usr/bin/env python3
"""Final Docker-only retention/closure audit for the exact TC264 eight reruns."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import phase1_artifacts as frozen


def read(path):
    return json.loads(Path(path).read_text())


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--output', required=True, type=Path)
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('Docker ubcc-dev:ubuntu20.04 required')
    output = frozen.repo_path(args.output)
    gate = read(output / 'final-gate.json')
    rows = read(output / 'rerun-results.json')
    assert len(rows) == 8 and gate['smoke_gate_pass'] and gate['counts'] == {'PASS': 93}
    previous = {r['item_id']: r for r in read(output / 'closure-audit.json')['per_item']} if (output / 'closure-audit.json').exists() else {}
    receipts = []
    for row in rows:
        log = frozen.repo_path(row['log_base'])
        assert {p.name for p in log.iterdir()} == {'summary.json', 'verdict.json'}
        assert row['status'] == 'PASS' and row['verified'] and row['verify_executed']
        assert row['exit_code'] == 0 and row['remaining_pids'] == []
        assert row['retention_policy'] == 'PASS_SUMMARY_VERDICT_ONLY'
        close, stats = row['evidence_close'], row['checker_stats']
        assert close['gzip_footers_verified'] and close['zstd_roundtrips_verified']
        assert stats['verdict'] == 'PASS' and stats['archives_verified'] and stats['data_complete_correct']
        assert stats['archive_count'] == close['evidence_files']
        assert all(not r['events'] and not r['remaining_pids'] for r in close['stop_receipts'].values())
        assert not row.get('stop_events') and not row.get('cleanup_events')
        assert all(v == 0 for v in row['child_exit_codes'].values())
        watchdog = json.loads(row['verdict_evidence']['watchdog_tc264.json'])
        assert watchdog['status'] == 'PASS_WATCHDOG'
        assert '>>> TC264 PASSED <<<' in row['verdict_evidence']['verify_tc264.log']
        # Remove only this attempt's generated launch/workload files, after the
        # launch hash/contract and all strict PASS/closure receipts are durable.
        build_run = ROOT / 'build/runs' / row['run_id']
        launch_bytes = sum(p.stat().st_size for p in build_run.rglob('*') if p.is_file()) if build_run.exists() else previous.get(row['item_id'], {}).get('deleted_generated_launch_bytes', 0)
        if build_run.exists():
            shutil.rmtree(build_run)
        assert not build_run.exists()
        receipts.append(dict(item_id=row['item_id'], run_id=row['run_id'],
            status=row['status'], checker_time_s=stats['checker_time_s'],
            peak_RSS_MiB=stats['peak_RSS_MiB'], decoded_bytes=stats['decoded_bytes'],
            archives=stats['archive_count'], gzip_footer_verified=True,
            zstd_roundtrip_verified=True, streaming_archives_verified=True,
            fences=stats['fences'], members=stats['members'],
            measured_scopes=3, rounds_per_scope=1000,
            execution_stages=['same-O3 six-instruction precheck', 'ish', 'osh', 'sy'],
            child_exit_codes=row['child_exit_codes'], watchdog_status=watchdog['status'],
            stop_path='none; normal endpoint exit and EOF drain',
            retained_files=sorted(p.name for p in log.iterdir()),
            deleted_generated_launch_bytes=launch_bytes))
    prior = read(output / 'prior-receipts-hashes.json')
    assert all(frozen.sha256(Path(path)) == digest for path, digest in prior.items())
    assert all(frozen.sha256(ROOT / name) == digest for name, digest in gate['build'].items())
    process_text = subprocess.check_output(['ps', '-eo', 'pid,args'], text=True)
    names = [r['run_id'] for r in rows]
    survivors = [line for line in process_text.splitlines() if any(name in line for name in names)]
    assert not survivors, survivors
    (output / 'final-processes.txt').write_text(process_text)
    if (output / 'scratch').exists():
        shutil.rmtree(output / 'scratch')
    source_hashes = {name: frozen.sha256(ROOT / name) for name in (
        'tools/streaming_order_checker.cc', 'scripts/check_streaming_order.py',
        'scripts/build_streaming_checker.sh', 'tests/e2e/verify.py',
        'tests/e2e/memory_order_verify.py', 'scripts/run_tc264_truncated_rerun.py')}
    audit = dict(status='PASS', per_item=receipts, prior_receipts_unchanged=True,
        artifacts_unchanged=True, remaining_processes=[], source_hashes=source_hashes,
        evidence_truncated=False, sigkill_used=False, memory_kill_used=False,
        all_eight_complete_and_judged=True, pass_retention='summary.json + verdict.json only',
        no_tmpfs_scratch=True)
    frozen.write_json(output / 'closure-audit.json', audit)
    gate.update(closure_audit='closure-audit.json', smoke_gate_closed=True,
        evidence_truncated=False, remaining_processes=[], source_hashes=source_hashes)
    frozen.write_json(output / 'final-gate.json', gate)
    frozen.write_json(output / 'summary.json', gate)
    with (output / 'rerun-results.tsv').open('w') as stream:
        stream.write('item_id\tstatus\tchecker_time_s\tpeak_RSS_MiB\treason\n')
        for r in receipts:
            stream.write('%s\tPASS\t%.3f\t%.3f\t\n' %
                (r['item_id'], r['checker_time_s'], r['peak_RSS_MiB']))
    with (output / 'results.tsv').open('w') as stream:
        stream.write('item_id\tstatus\treason\n')
        for row in read(output / 'results.json'):
            stream.write('%s\t%s\t%s\n' % (row['item_id'], row['status'], row['reason']))
    print(json.dumps(dict(gate=gate, audit=audit), indent=2))


if __name__ == '__main__':
    main()
