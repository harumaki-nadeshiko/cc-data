"""Post-verifier retention: strict PASS keeps summary/verdict; otherwise zstd.

Only call after all owned writers, watchdog readers and checkers have exited.
Every archive is decompressed and SHA256 checked before its input is unlinked.
"""
import gzip
import json
from pathlib import Path
import shutil

from zstd_archive import transform


def protected(path):
    name = path.name.lower()
    return ('reports' in path.parts or name.startswith(('summary', 'verdict', 'results.'))
            or name.startswith('verify_') or name == 'result.json')


def byte_size(roots):
    return sum(p.lstat().st_size for root in roots if root.exists()
               for p in root.rglob('*') if p.is_file() and not p.is_symlink())


def archive_file(path, decode_gzip=False):
    """Bounded-memory, atomic archive with a verified lossless receipt."""
    path = Path(path)
    target = path.with_name((path.name[:-3] if decode_gzip else path.name) + '.zst')
    temp = target.with_name(target.name + '.tmp')
    opener = gzip.open if decode_gzip else open
    try:
        with opener(path, 'rb') as source, temp.open('wb') as destination:
            digest, size = transform(source, destination)
        with temp.open('rb') as source:
            check, check_size = transform(source, None, decompress=True)
        if (check, check_size) != (digest, size):
            raise RuntimeError('archive integrity mismatch: ' + str(path))
        # Decoded gzip is recompressed only when it actually saves disk. In the
        # other case retain the original gzip losslessly inside a zstd frame.
        if decode_gzip and temp.stat().st_size >= path.stat().st_size:
            temp.unlink()
            return archive_file(path)
        receipt = dict(raw_log_path=str(path), archive_path=str(target), sha256=digest,
                       raw_bytes=path.stat().st_size, decoded_bytes=size,
                       archive_bytes=temp.stat().st_size, lossless_verified=True,
                       gzip_decoded=decode_gzip)
        temp.replace(target)
        target.with_name(target.name + '.archive.json').write_text(json.dumps(receipt, indent=2) + '\n')
        path.unlink()
        return receipt
    except (EOFError, OSError):
        # A timed-out run can leave an unterminated gzip member.  Do not lose
        # the evidence: archive the raw gzip bytes losslessly in a zstd frame.
        if decode_gzip:
            if temp.exists():
                temp.unlink()
            return archive_file(path, decode_gzip=False)
        raise
    finally:
        if temp.exists():
            temp.unlink()


def archive_run(row):
    if not Path('/.dockerenv').exists():
        raise RuntimeError('Docker required')
    log = Path(row['log_base'])
    guest = Path(row['guest_output'])
    roots = (log, guest)
    row.setdefault('output_bytes_before_archive', byte_size(roots))
    row.setdefault('evidence_bytes', sum(p.stat().st_size for p in log.rglob('*.oev.gz')))
    strict_pass = (row.get('status') == 'PASS' and row.get('verified') is True
                   and row.get('exit_code') == 0 and row.get('verify_executed') is True)
    if row.get('status') == 'PASS' and not strict_pass:
        raise RuntimeError('refusing PASS pruning without determinate strict verifier receipt')
    if strict_pass:
        # These are verdict evidence, not raw logs. Preserve every verifier
        # conclusion and operational close/identity receipt inside one verdict.
        evidence = {}
        for pattern in ('verify_*.log', 'watchdog_*.json', 'supervisor-result.json',
                        'checker-stats.json', '*manifest*.json', 'launch_manifest.txt'):
            for path in log.glob(pattern):
                if path.stat().st_size <= 4 * 1024 * 1024:
                    evidence[path.name] = path.read_text()
        row.update(retention_policy='PASS_SUMMARY_VERDICT_ONLY', verdict_evidence=evidence)
        for path in sorted(log.iterdir()):
            # Never remove reports, existing summaries or verdicts/results.
            if protected(path) and not path.name.startswith('verify_') and path.name != 'result.json':
                continue
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
        if guest.exists():
            shutil.rmtree(guest)
        row['archives'] = []
    else:
        receipts = []
        for root in roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob('*')):
                if (not path.is_file() or path.is_symlink() or protected(path)
                        or path.suffix in ('.zst', '.gz') and not path.name.endswith('.oev.gz')):
                    continue
                if (path.suffix in ('.log', '.txt', '.jsonl') or path.name.startswith('simout_n')
                        or path.name.endswith('.oev.gz')):
                    receipts.append(archive_file(path, decode_gzip=path.name.endswith('.oev.gz')))
        row.update(retention_policy='NONPASS_LOSSLESS_ZSTD', archives=receipts)
    row['output_bytes_after_archive'] = byte_size(roots)
    summary = {k: row.get(k) for k in ('item_id', 'run_id', 'status', 'reason', 'verified',
        'verify_executed', 'exit_code', 'identity', 'run_identity', 'retention_policy',
        'output_bytes_before_archive', 'output_bytes_after_archive', 'evidence_bytes')}
    (log / 'summary.json').write_text(json.dumps(summary, indent=2) + '\n')
    (log / 'verdict.json').write_text(json.dumps(row, indent=2) + '\n')
