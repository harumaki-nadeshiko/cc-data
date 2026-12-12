#!/usr/bin/env python3
"""Docker-only post-run initialization evidence summary; never changes verdicts."""
import argparse
import json
from pathlib import Path
import re

import phase4_baseline as p4


def main():
    if not Path('/.dockerenv').exists():
        raise SystemExit('Docker required')
    p = argparse.ArgumentParser(__doc__)
    p.add_argument('--root', type=Path, required=True)
    a = p.parse_args()
    rows = []
    for result_path in sorted(a.root.glob('*/*/result.json')):
        run = result_path.parent
        result = json.loads(result_path.read_text())
        node = result['per_node']['0']
        stats = (run / 'node0/stats.txt').read_text()
        final_stats = {key: re.findall(r'^' + key + r'\s+(\S+)', stats, re.M)[-1:]
                       for key in ('simTicks', 'simInsts', 'hostSeconds', 'hostInstRate')}
        guest = (run / 'node0/guest.log').read_text()
        error = (run / 'node0/guest.err').read_text()
        # gem5 SE clock_gettime adds seconds_since_epoch=1e9. Do NOT report
        # absolute monotonic ns (around 1e18) as simulated elapsed duration.
        event_times = []
        for kind, identity, absolute in re.findall(r'P4 (REQUEST|RETURN) node=0 id=(\d+) (?:send|response)_ns=(\d+)', guest):
            event_times.append(dict(kind=kind, identity=int(identity),
                guest_clock_ns=int(absolute), elapsed_sim_seconds=(int(absolute)-10**18)/10**9))
        markers = {}
        for label, pattern in dict(main='RW_RATIO = ', ycsb_initialized='ycsb initialization finished',
            dsm_attached='cxlalloc initialized for thread 0', worker='Executor 0 starts.',
            coordinator_exit='Coordinator exits.').items():
            matches = [s for s in error.splitlines() if pattern in s]
            if matches:
                time = re.search(r'I\d+ \d+:\d+:\d+\.(\d{6})', matches[0])
                markers[label] = dict(line=matches[0], elapsed_sim_seconds=int(time[1])/1e6 if time else None)
        launch = json.loads((run / 'launch.json').read_text())
        config = json.loads((run / 'node0/config.json').read_text())
        guest_env = config['system']['cpu'][0]['workload'][0]['env']
        final_env = json.loads((run / 'node0/final-environment.json').read_text())
        samples_path = run / 'diagnostic-60s.jsonl'
        samples = [json.loads(s) for s in samples_path.read_text().splitlines()] if samples_path.exists() else []
        rows.append(dict(run=str(run), arm=result['arm'], status=result['status'],
            functional_checks_passed=result['functional_checks_passed'], passed=result['passed'],
            wall_seconds=result['wall_seconds'], sim_seconds=node['sim_seconds'], counts=result['counts'],
            failed_checks=[k for k, v in node['checks'].items() if not v],
            final_stats=final_stats, guest_events=event_times, initialization=markers,
            observed_wall_stages=result.get('initialization_stages'),
            evidence_checks=dict(entered_main='RW_RATIO = ' in error,
                ycsb_initialized='ycsb initialization finished' in error,
                dsm_attached='cxlalloc initialized for thread 0' in error,
                coordinator_exit='Coordinator exits.' in error,
                guest_user_env='USER=tigon' in guest_env, p3_enabled=final_env.get('P3_PERSISTENT_DEVICE') == '1',
                launch_env_matches=all(final_env.get(k) == v for k, v in launch['environments']['gem5-0'].items())),
            guest_env_note='USER=tigon in node0/config.json; NSS socket not observed',
            natural_exits=result['exits_before_cleanup'], wal_bytes=node['wal_bytes'], drain=node['drain'],
            protocol=node['protocol_responsibilities'], samples=samples,
            sha256={name:p4.sha(run/name) for name in ('gem5-0.log', 'ubio-0.log', 'network.log',
                'launch.json', 'result.json', 'node0/guest.log', 'node0/guest.err')},
            raw_gem5_bytes=result['observers']['gem5-0']['counters']['raw_bytes']))
    p4.save(a.root / 'initialization-summary.json', dict(runs=rows, passed=False,
        acceptance='independent value/delivery/calibration still missing',
        source_sha256=p4.sha(Path(__file__))))
    for row in rows:
        print(json.dumps({k:row[k] for k in ('run','arm','status','functional_checks_passed','wall_seconds','sim_seconds','counts','failed_checks','final_stats','guest_events','observed_wall_stages')},indent=2))


if __name__ == '__main__':
    main()
