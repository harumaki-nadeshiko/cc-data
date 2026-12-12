#!/usr/bin/env python3
"""Docker-only read/receipt audit; retain original results, never promote a verdict."""
import argparse
import json
from pathlib import Path
import re
import subprocess

import phase4_baseline as p4


def launch_audit(campaign, nodes):
    plans = []
    for arm in ('vanilla', 'optimized', 'ha-vi'):
        paths = list(campaign.glob('%dn1s-%s-s*/launch.json' % (nodes, arm)))
        if len(paths) != 1:
            return False
        path = paths[0]
        data = json.loads(path.read_text())
        data = {k: data[k] for k in ('commands', 'environments')}
        ipc = data['environments']['network']['UBCC_IPC_DIR']
        session = data['environments']['network']['M1_SESSION_ID']
        text = json.dumps(data).replace(str(path.parent), '<RUN>').replace(ipc, '<IPC>').replace(session, '<SESSION>')
        plans.append(p4.normalized_plan(json.loads(text)))
    return plans[0] == plans[1] == plans[2]


def main():
    if not Path('/.dockerenv').exists():
        raise SystemExit('Docker required')
    p = argparse.ArgumentParser(__doc__)
    p.add_argument('--campaign', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    a = p.parse_args()
    campaign = a.campaign.resolve()
    receipt = json.loads((campaign / 'campaign.json').read_text())
    rows = []
    running_ps = subprocess.check_output(['ps', '-eo', 'pid,args'], text=True)
    for nodes in receipt['nodes']:
        for arm in receipt['arms']:
            run = campaign / ('%dn1s-%s-s%d' % (nodes, arm, receipt['seed']))
            result = json.loads((run / 'result.json').read_text()) if (run / 'result.json').exists() else {}
            nodes_data = result.get('per_node', {})
            terminals = {}
            for n in range(nodes):
                terminal = {}
                for name in ('gem5-%d.log' % n, 'ubio-%d.log' % n):
                    path = run / name
                    if not path.exists():
                        continue
                    text = path.read_text(errors='replace').split('P4 TERMINAL TAIL', 1)[0]
                    for tag in ('ORDER-STATE', 'UBCC-STATE', 'HOME-ORDER-STATE', 'NODE-STATE', 'CPU-STATE', 'EP-STATE'):
                        matches = re.findall(r'\[' + tag + r'\].*', text)
                        if matches:
                            terminal[tag] = p4.fields(matches[-1])
                terminals[str(n)] = terminal
            nodes_receipts = []
            for n, d in nodes_data.items():
                nodes_receipts.append(dict(node=int(n), requests=d['requests'], returns=d['returns'],
                    committed=d['committed'], wal_bytes=d['wal_bytes'], sim_seconds=d['sim_seconds'],
                    drain=d['drain'], failed_checks=[k for k, ok in d['checks'].items() if not ok],
                    terminal=terminals.get(n, {})))
            natural = result.get('exits_before_cleanup', {})
            row = dict(nodes=nodes, arm=arm, seed=receipt['seed'], status=result.get('status', 'MISSING_RESULT'),
                passed=False, original_result_sha256=p4.sha(run / 'result.json') if result else None,
                functional_checks_passed=result.get('functional_checks_passed', False),
                arm_receipts_match=result.get('arm_receipts_match', False),
                wall_seconds=result.get('wall_seconds'), counts={key: sum(d.get(key, 0) for d in nodes_data.values())
                    for key in ('requests', 'returns', 'committed')},
                exits_before_cleanup=natural, exits_after_cleanup=result.get('exits_after_cleanup', {}),
                errors=result.get('errors', []), missing_evidence=result.get('missing_evidence', []),
                final_env_count=len(list(run.glob('node*/final-environment.json'))),
                disk_bytes=sum(f.stat().st_size for f in run.rglob('*') if f.is_file()),
                per_node=nodes_receipts, actual_launch_authorized_only=launch_audit(campaign, nodes),
                network=result.get('network'), output=str(run))
            # A snapshot with all counters zero is not terminal if killed/timeout.
            row['all_guests_natural_zero'] = all(natural.get('gem5-%d' % n) == 0 for n in range(nodes))
            rows.append(row)
    artifacts = receipt['artifacts']
    present_hashes = {name: p4.sha(Path(name)) for name in artifacts if Path(name).is_file()}
    mismatches = {name: dict(recorded=value, now=present_hashes.get(name)) for name, value in artifacts.items()
                  if present_hashes.get(name) != value}
    # Detector examines the exact command's argv[0], not ps substring matches.
    active = []
    for entry in Path('/proc').iterdir():
        if not entry.name.isdigit():
            continue
        try:
            cmd = (entry / 'cmdline').read_bytes().split(b'\0')
            if cmd and Path(cmd[0].decode()).name in ('gem5-validate.fast', 'ubio', 'networksim'):
                active.append(dict(pid=int(entry.name), argv=[x.decode(errors='replace') for x in cmd if x]))
        except (OSError, ValueError):
            continue
    a.out.mkdir(parents=True, exist_ok=False)
    (a.out / 'processes.txt').write_text(running_ps)
    result = dict(passed=False, counts={status: sum(r['status'] == status for r in rows)
        for status in sorted({r['status'] for r in rows})}, runs=rows,
        artifacts_current_mismatches=mismatches, active_simulator_children=active,
        collector_sha256=p4.sha(Path(__file__)), verifier_sha256=p4.sha(Path(p4.__file__)))
    p4.save(a.out / 'audit.json', result)
    print(json.dumps(dict(counts=result['counts'], active_children=len(active),
                          artifact_mismatches=len(mismatches), output=str(a.out)), indent=2))
    for r in rows:
        print('%dn1s %-9s %-18s wall=%s req/ret/txn=%s env=%d bytes=%d' % (
            r['nodes'], r['arm'], r['status'], r['wall_seconds'], r['counts'], r['final_env_count'], r['disk_bytes']))


if __name__ == '__main__':
    main()
