#!/usr/bin/env python3
"""Docker-only multi-node receipt summary; never upgrades failed/missing evidence."""
import argparse
import json
from pathlib import Path
import re

import phase4_baseline as p4


def main():
    if not Path('/.dockerenv').exists():
        raise SystemExit('Docker required')
    parser = argparse.ArgumentParser(__doc__)
    parser.add_argument('--campaign', type=Path, required=True)
    args = parser.parse_args()
    root = args.campaign.resolve()
    rows = []
    for path in sorted(root.glob('*/result.json')):
        r = json.loads(path.read_text())
        per_node = {}
        for node, d in r['per_node'].items():
            out = path.parent / ('node' + node)
            stats = (out / 'stats.txt').read_text(errors='replace') if (out / 'stats.txt').exists() else ''
            stats_bytes = (out / 'stats.txt').stat().st_size if (out / 'stats.txt').exists() else 0
            final_ticks = re.findall(r'^finalTick\s+(\d+)', stats, re.M)
            expected_tick = d.get('drain', {}).get('end_tick')
            per_node[node] = dict(sim_seconds=d['sim_seconds'], last_observed_tick=d.get('last_observed_tick'),
                counts={k: d[k] for k in ('requests', 'returns', 'committed')},
                gem5_exit=r['exits_before_cleanup'].get('gem5-' + node),
                ubio_exit=r['exits_before_cleanup'].get('ubio-' + node),
                wal_bytes=d['wal_bytes'], ring=d['ring'], drain=d['drain'],
                failed_checks=[k for k, v in d['checks'].items() if not v],
                checks=d['checks'], protocol=d['protocol_responsibilities'],
                input_trace=d['input_trace'], final_stats={key: re.findall(r'^' + key + r'\s+(\S+)', stats, re.M)[-1:]
                    for key in ('simTicks', 'simInsts', 'hostSeconds')},
                stats_observation=dict(bytes=stats_bytes, hit_file_limit=stats_bytes >= 32 << 20,
                    complete_dumps=stats.count('End Simulation Statistics'),
                    last_stats_tick=int(final_ticks[-1]) if final_ticks else None,
                    drain_end_tick=expected_tick,
                    final_stats_fresh=bool(final_ticks) and int(final_ticks[-1]) == expected_tick))
        diag = path.parent / 'diagnostic-60s.jsonl'
        rows.append(dict(nodes=r['nodes'], arm=r['arm'], status=r['status'], passed=r['passed'],
            wall_seconds=r['wall_seconds'], counts=r['counts'], functional_checks_passed=r['functional_checks_passed'],
            arm_receipts_match=r['arm_receipts_match'], errors=r['errors'],
            paired_input_traces_equal=r.get('paired_input_traces_equal'),
            actual_launch_authorized_only=r.get('actual_launch_authorized_only'),
            missing_evidence=r['missing_evidence'], per_node=per_node,
            snapshot_count=len(diag.read_text().splitlines()) if diag.exists() else 0,
            disk_bytes=sum(p.stat().st_size for p in path.parent.rglob('*') if p.is_file()),
            result_sha256=p4.sha(path), output=str(path.parent)))
        rows[-1]['diagnostic_stats_complete'] = all(d['stats_observation']['final_stats_fresh'] for d in per_node.values())
        rows[-1]['observation_blockers'] = ([] if rows[-1]['diagnostic_stats_complete'] else
            ['stats.txt reached 32MiB file cap: later 60s instruction samples stale; do not infer progress or final insts'])
    p4.save(root / 'topology-summary.json', dict(passed=False, runs=rows,
        counts={status: sum(r['status'] == status for r in rows) for status in sorted({r['status'] for r in rows})},
        script_sha256=p4.sha(Path(__file__))))
    for r in rows:
        print(json.dumps({k: r[k] for k in ('nodes', 'arm', 'status', 'functional_checks_passed', 'wall_seconds', 'counts',
            'snapshot_count', 'disk_bytes', 'paired_input_traces_equal', 'actual_launch_authorized_only', 'errors')}))
        print(json.dumps(r['per_node'], indent=2))


if __name__ == '__main__':
    main()
