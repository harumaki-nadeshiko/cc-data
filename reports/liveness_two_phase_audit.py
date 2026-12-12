"""Read-only audit of the two immutable Docker samples."""
import json
from pathlib import Path
import re


root = Path(__file__).resolve().parents[1]
report = {}
for phase, name in (('A', 'phase-a-sample-v3'), ('B', 'phase-b-sample')):
    output = root / 'logs' / name
    rows = json.loads((output / 'results.json').read_text())
    audited = []
    for row in rows:
        base = Path(row['log_base'])
        guest = Path(row['guest_output'])
        sizes = [p.stat().st_size for p in base.rglob('*') if p.is_file()]
        guest_bytes = sum(p.stat().st_size for p in guest.rglob('*') if p.is_file())
        rounds = {}
        for path in guest.glob('node*/simout_n*'):
            for line in path.open(errors='replace'):
                if '[ORDER_ROUND_DONE]' in line:
                    event = dict(re.findall(r'(\w+)=([^\s]+)', line))
                    stage = event.get('stage', 'main')
                    rounds[stage] = max(rounds.get(stage, -1), int(event['round']))
        watchdog_file = base / ('watchdog_tc%d.json' % row['tc'])
        watchdog = json.loads(watchdog_file.read_text()) if watchdog_file.exists() else {}
        supervisor_file = base / 'supervisor-result.json'
        supervisor = json.loads(supervisor_file.read_text()) if supervisor_file.exists() else {}
        audited.append(dict(item_id=row['item_id'], status=row['status'], reason=row['reason'],
            log_base=row['log_base'], elapsed_sec=row['elapsed_sec'],
            watchdog=watchdog.get('status'), rounds=rounds,
            output_bytes=sum(sizes), guest_bytes=guest_bytes,
            evidence_bytes=sum(p.stat().st_size for p in base.rglob('*.oev.gz')),
            peak_rss_kib=row.get('peak_rss_kib'),
            max_snapshot_lag_bytes=max((f.get('lagBytes', 0) for f in watchdog.get('files', {}).values()), default=0),
            remaining_pids=supervisor.get('remaining_pids'), cleanup_error=row.get('cleanup_error'),
            stage_durations=row.get('stage_durations')))
    report[phase] = dict(summary=json.loads((output / 'summary.json').read_text()),
        final_hash=json.loads((output / 'final-hash-check.json').read_text()),
        items=audited, max_output_bytes=max(r['output_bytes'] for r in audited),
        max_peak_rss_kib=max(r.get('peak_rss_kib') or 0 for r in audited),
        missing_supervisor_receipts=[r['item_id'] for r in audited if r['remaining_pids'] is None],
        cleanup_errors=[r['item_id'] for r in audited if r['cleanup_error'] or r['remaining_pids']])
target = root / 'logs/liveness-two-phase-audit.json'
target.write_text(json.dumps(report, indent=2) + '\n')
for phase, data in report.items():
    print(phase, data['summary'], 'max_bytes=', data['max_output_bytes'], 'cleanup=', data['cleanup_errors'])
    for row in sorted(data['items'], key=lambda r: r['item_id']):
        print(row['status'], row['item_id'], 'rounds=', row['rounds'], 'watchdog=', row['watchdog'],
              'bytes=', row['output_bytes'], 'remaining=', row['remaining_pids'])
