#!/usr/bin/env python3
"""Single-point RU experiment / bounded regression, inside Docker only.

Mount the historical three-arm campaign read-only at /campaign. Results go to
/workspace/ru-combine-validation, never into the historical campaign.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess


def main():
    if not Path('/.dockerenv').exists():
        raise SystemExit('Docker required')
    parser = argparse.ArgumentParser()
    parser.add_argument('--flag', choices=('0', '1'), required=True)
    parser.add_argument('--tc', type=int, default=230)
    parser.add_argument('--profile', choices=('ubcc', 'ha-vi'), default='ubcc')
    parser.add_argument('--pressure', type=int, default=50)
    parser.add_argument('--cpuset', default=None)
    parser.add_argument('--topology', choices=('3n1s', '2n1s'), default='3n1s')
    parser.add_argument('--output-root', type=Path,
                        default=Path('/workspace/ru-combine-validation'))
    parser.add_argument('--clear-profile', choices=('ack', 'lossless-oneway'))
    args = parser.parse_args()
    if not args.output_root.is_absolute():
        parser.error('--output-root must be absolute')
    reference = Path('/campaign/results/3n1s/tc230/p50/ubcc/requested.json')
    env = json.loads(reference.read_text())['env']
    name = f'{args.profile}-flag{args.flag}-tc{args.tc}-p{args.pressure}'
    if args.topology != '3n1s':
        name += '-' + args.topology
    if args.clear_profile:
        name += '-' + args.clear_profile
    output = args.output_root / name
    output.mkdir(parents=True, exist_ok=False)
    run_id = 'rucomb_' + hashlib.sha256(name.encode()).hexdigest()[:12]
    env.update(UBCC_RU_COMBINE=args.flag, E2E_RUN_ID=run_id,
               E2E_IPC_DIR='/tmp/' + run_id, LOG_BASE=str(output),
               EP_HA_PROFILE=args.profile, L3_PRESSURE_LEVEL=str(args.pressure),
               OURCC_CLEAR_PROFILE='lossless-oneway' if args.profile == 'ubcc' else 'ack',
               TIMEOUT_SEC='900', STALL_TIMEOUT_SEC='300',
               EP_SUPERVISOR_PROGRESS_STALL_SEC='300',
               EP_SUPERVISOR_STARTUP_STALL_SEC='300')
    if args.cpuset:
        env['EP_DOCKER_CPUSET'] = args.cpuset
    if args.topology == '2n1s':
        env['HA_EXACT_BYTES'] = '134217728'
    if args.clear_profile:
        env['OURCC_CLEAR_PROFILE'] = args.clear_profile
    command = ['taskset', '-c', env['EP_DOCKER_CPUSET'], 'bash',
               '/workspace/tests/e2e/run_multi.sh', '--' + args.topology, str(args.tc)]
    (output / 'requested.json').write_text(json.dumps(
        {'env': env, 'command': command}, indent=2) + '\n')
    with (output / 'controller.log').open('w') as stream:
        rc = subprocess.call(command, cwd='/workspace', env=env,
                             stdout=stream, stderr=subprocess.STDOUT)
    verifier = output / f'verify_tc{args.tc}.log'
    passed = rc == 0 and verifier.exists() and verifier.read_text().rstrip().endswith(
        f'>>> TC{args.tc} PASSED <<<')
    row = dict(name=name, returncode=rc, status='PASS' if passed else 'FAIL')
    if args.tc == 230:
        timers = []
        for log in output.glob('simout_tc*_node*.log'):
            for line in log.read_text(errors='replace').splitlines():
                if '[GUEST-TIMER]' in line and 'phase=topology_all_sharer_to_writer' in line:
                    fields = dict(re.findall(r'(\w+)=([^\s]+)', line))
                    timers.append(int(fields['counter_ticks']) * 1e9 /
                                  int(fields['operations']) / int(fields['counter_frequency_hz']))
        row['primary_ns'] = max(timers) if timers else None
    row['sha256'] = {}
    for path in ('/workspace/gem5/build/ARM/gem5.opt', '/workspace/build/bin/ubio'):
        digest = hashlib.sha256()
        with open(path, 'rb') as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b''):
                digest.update(block)
        row['sha256'][path] = digest.hexdigest()
    (output / 'result.json').write_text(json.dumps(row, indent=2) + '\n')
    print(json.dumps(row), flush=True)
    raise SystemExit(0 if passed else 1)


if __name__ == '__main__':
    main()
