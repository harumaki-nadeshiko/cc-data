"""Read-only audit of the 36-item evidence/adaptive-budget sample; Docker only."""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys
import io
import re
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from zstd_archive import transform

assert Path('/.dockerenv').exists(), 'Docker required'
p = argparse.ArgumentParser()
p.add_argument('output', type=Path)
args = p.parse_args()
rows = json.loads((args.output / 'results.json').read_text())
audits = []
for row in rows:
    root = Path(row['log_base'])
    watchdog = root / ('watchdog_tc%d.json' % row['tc'])
    wd = json.loads(watchdog.read_text()) if watchdog.exists() else {}
    supervisor = root / 'supervisor-result.json'
    sp = json.loads(supervisor.read_text()) if supervisor.exists() else {}
    verdict = root / ('verify_tc%d.log' % row['tc'])
    observation = row.get('observation', {})
    rounds = {}
    for path in Path(row['guest_output']).glob('node*/simout_n*'):
        if path.name.endswith('.archive.json'): continue
        if path.suffix == '.zst':
            text = io.BytesIO()
            with path.open('rb') as stream: transform(stream, text, True)
            lines = text.getvalue().decode(errors='replace').splitlines()
        else:
            lines = path.read_text(errors='replace').splitlines()
        for line in lines:
            if '[ORDER_ROUND_DONE]' in line:
                e = dict(re.findall(r'(\w+)=([^\s]+)', line))
                rounds[e['stage']] = max(rounds.get(e['stage'], -1), int(e['round']))
    nodes = observation.get('nodes', {})
    pending = {n: e.get('pending') for n, e in nodes.items()}
    closed = observation.get('endpoints_closed_monotonic')
    entered = observation.get('guest_done_monotonic')
    audit = dict(item_id=row['item_id'], status=row['status'], reason=row['reason'],
        elapsed_sec=row['elapsed_sec'], tc=row['tc'], topo=row['topo'], arm=row['arm'],
        completed_round_max=rounds,
        rounds=row['rounds'], variant=row.get('variant'), log_base=row['log_base'],
        guest_output=row['guest_output'], watchdog=wd.get('status'), business=wd.get('business'),
        verifier=verdict.read_text() if verdict.exists() else None,
        observation=observation, final_pending=pending,
        drain_completed=bool(nodes) and all(v == 0 for v in pending.values()) and closed is not None,
        observation_seconds=closed - entered if closed is not None and entered is not None else None,
        remaining_pids=sp.get('remaining_pids'), cleanup_error=row.get('cleanup_error'),
        timeout_kind=row.get('timeout_kind'), resource_result=row.get('resource_result'),
        stage_durations=row.get('stage_durations'),
        output_bytes_before_archive=row.get('output_bytes_before_archive'),
        output_bytes_after_archive=row.get('output_bytes_after_archive'),
        evidence_bytes=row.get('evidence_bytes'), archive_error=row.get('archive_error'),
        archives=len(row.get('archives', [])))
    audits.append(audit)
result = dict(total=len(audits), counts=dict(Counter(r['status'] for r in audits)), items=audits,
    max_output_bytes_before_archive=max((r.get('output_bytes_before_archive') or 0 for r in audits), default=0),
    max_output_bytes_after_archive=max((r.get('output_bytes_after_archive') or 0 for r in audits), default=0),
    max_evidence_bytes=max((r.get('evidence_bytes') or 0 for r in audits), default=0),
    max_observation_seconds=max((r.get('observation_seconds') or 0 for r in audits), default=0),
    cleanup_errors=[r['item_id'] for r in audits if r['remaining_pids'] != [] or r['cleanup_error']],
    archive_errors=[r['item_id'] for r in audits if r['archive_error']],
    resource_results=[r['item_id'] for r in audits if r['resource_result']])
(args.output / 'audit.json').write_text(json.dumps(result, indent=2) + '\n')
print(json.dumps({k: v for k, v in result.items() if k != 'items'}, indent=2))
for row in sorted(audits, key=lambda r: r['item_id']):
    print(row['status'], row['item_id'], 'drain=', row['drain_completed'],
        'observation_sec=', row['observation_seconds'], 'bytes=', row['output_bytes_before_archive'],
        'verifier=', repr(row['verifier']), 'watchdog=', row['watchdog'])
