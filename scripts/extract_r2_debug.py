#!/usr/bin/env python3
"""Index decisive raw observations without altering verification or raw logs."""
import collections
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path


def main():
    root = Path(sys.argv[1]).resolve()
    results = json.loads((root / 'results.json').read_text())
    # Early fatal/child exits skip run_multi's normal simout copy. Preserve those
    # guest files too, and replay only the diagnostic verifier on completed runs.
    for result in results:
        base=Path(result['log_base'])
        matrix_root=Path(__file__).resolve().parents[1]
        guest=matrix_root/'build/runs'/result['run_id']/f'tc{result["tc"]}/m5out'
        if guest.exists():
            shutil.copytree(guest,base/'guest',dirs_exist_ok=True)
        if result.get('verify_executed'):
            simouts=sorted(base.glob('simout*.log'))
            faults=sorted(base.glob('*/stderr.log'))+sorted(base.glob('*/stdout.log'))
            faults += [base/'launch_manifest.txt']
            env=dict(__import__('os').environ,EP_SE_TEST_ROUNDS=str(result['rounds']))
            with (base/'verify_debug_replay.log').open('w') as stream:
                code=subprocess.call([sys.executable,str(matrix_root/'tests/e2e/verify.py'),
                    '--tc',str(result['tc']),'--simout',*map(str,simouts),
                    '--fault-log',*map(str,faults)],env=env,stdout=stream,stderr=subprocess.STDOUT)
            # This is not a replacement result and cannot relax acceptance.
            (base/'verify_debug_replay.exit').write_text(str(code)+'\n')
    index = []
    with (root / 'decisive.log').open('w') as out:
        for result in results:
            base = Path(result['log_base'])
            out.write('\n### ' + result['item_id'] + '\n')
            out.write(json.dumps({key: result.get(key) for key in (
                'status', 'reason', 'environment', 'failure_stage', 'first_failed_child',
                'child_exit_code', 'fatal_file', 'fatal_line', 'watchdog_status', 'verify_executed')}) + '\n')
            counts, shown = collections.Counter(), collections.Counter()
            files = sorted(base.glob('*/stdout.log')) + sorted(base.glob('*/stderr.log'))
            files += sorted(base.glob('simout*.log')) + sorted(base.glob('verify*.log'))
            for path in files:
                with path.open(errors='replace') as stream:
                    for number, line in enumerate(stream, 1):
                        marker = re.search(r'\[(LLSC-[A-Z-]+|HA-GATE-MISMATCH|BARRIER-ADMIT|'
                                           r'ATOMIC-ADMIT|ATOMIC-RELEASE|ATOMIC-REVOKE|SE-RESULT|'
                                           r'SE-LLSC-EVIDENCE|ATOMIC)\]', line)
                        if not marker:
                            continue
                        fields = dict(re.findall(r'([A-Za-z_]+)=([^\s]+)', line))
                        key = marker[1]
                        if key == 'ATOMIC' and fields.get('phase') != 'COMMIT':
                            continue
                        key += ':' + fields.get('event', fields.get('phase', fields.get('control_kind', '')))
                        counts[key] += 1
                        # Keep each real terminal/guard decision and the first four
                        # instances of every other event, with source line numbers.
                        always = marker[1] in ('LLSC-SUMMARY', 'HA-GATE-MISMATCH', 'SE-RESULT',
                                              'LLSC-VERIFY-DEBUG', 'SE-LLSC-EVIDENCE')
                        always |= fields.get('counted')=='0' or fields.get('cause')=='no_cache_entry'
                        if always or shown[key] < 4:
                            out.write(f'{path.relative_to(root)}:{number}: {line.rstrip()}\n')
                            shown[key] += 1
            out.write('RAW_EVENT_COUNTS ' + json.dumps(counts, sort_keys=True) + '\n')
            index.append(dict(item_id=result['item_id'], raw_event_counts=dict(counts),
                              result=str((base/'result.json').relative_to(root))))
    (root/'debug-index.json').write_text(json.dumps(index, indent=2)+'\n')
    print(json.dumps(dict(items=len(results), root=str(root),
                         decisive=str(root/'decisive.log'), index=str(root/'debug-index.json'))))


if __name__ == '__main__':
    main()
