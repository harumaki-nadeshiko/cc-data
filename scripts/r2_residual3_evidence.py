#!/usr/bin/env python3
"""Audit actual residual-3 runs, keeping coverage failures and watchdog separate."""
import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[1]


def fields(text):
    return dict(re.findall(r'([A-Za-z_]+)=([^\s]+)', text))


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def main():
    p = argparse.ArgumentParser()
    p.add_argument('output', type=Path)
    p.add_argument('--freeze', action='store_true')
    args = p.parse_args()
    if not Path('/.dockerenv').exists():
        p.error('Docker ubcc-dev:ubuntu20.04 required')
    artifacts = [ROOT/'build/ARM/gem5.opt'] + sorted((ROOT/'build/bin').glob('*'))
    artifacts += sorted((ROOT/'build/m1/bin').glob('*'))
    artifacts += sorted((ROOT/'build/m1/workloads').glob('*.elf'))
    frozen = ROOT/'build/m1/RESIDUAL3-SHA256SUMS.json'
    hashes = {str(f.relative_to(ROOT)): digest(f) for f in artifacts if f.is_file()}
    if args.freeze:
        if frozen.exists():
            raise RuntimeError('refusing to replace frozen artifact hashes')
        frozen.write_text(json.dumps(hashes, indent=2)+'\n')
    unchanged = frozen.exists() and hashes == json.loads(frozen.read_text())
    stages, details = {}, []
    for stage in sorted(args.output.iterdir()):
        result = stage/'results.json'
        if not result.is_file():
            continue
        records = json.loads(result.read_text())
        classes = defaultdict(list)
        for r in records:
            classes[(r['tc'], r['llsc_mode'], r['topo'])].append(r)
            base = Path(r['log_base'])
            watch = base/f'watchdog_tc{r["tc"]}.json'
            w = json.loads(watch.read_text()) if watch.exists() else {}
            entry = {k: r.get(k) for k in ('item_id','tc','arm','entry','topo','rounds',
                     'threads','status','reason','watchdog_status','child_exit_codes','log_base')}
            entry.update(business=w.get('business'), pending=w.get('pending'),
                         oldest=w.get('oldest'), guest=[], sc_miss=0,
                         sc_miss_mutations=0, target_sc_successes=0,
                         target_sc_failures=0, final_evidence=[])
            for log in sorted(base.glob('simout*.log')):
                entry['guest'] += [s for s in log.read_text(errors='replace').splitlines()
                                   if any(m in s for m in ('[SE-COLD]','[SE-FIRST]',
                                          '[SE-FINAL]','[SE-RESULT]','[M1-RESULT]'))]
            requester = base/f'gem5_tc{r["tc"]}_node0/stderr.log'
            if requester.is_file():
                sc_pending = set()
                for s in requester.read_text(errors='replace').splitlines():
                    e = fields(s)
                    if e.get('phase') == 'SC_MISS_COMPLETE':
                        entry['sc_miss'] += 1
                        sc_pending.add((e.get('seq'), e.get('pa')))
                    if e.get('phase') == 'STORE_MUTATE' and (e.get('seq'), e.get('pa')) in sc_pending:
                        entry['sc_miss_mutations'] += 1
                    if '[LLSC-CAUSE]' in s and e.get('event') in ('sc_return', 'sc_local_reject'):
                        if (int(e.get('line', '0'), 0) & 0x7ffffff) == 0x40000:
                            entry['target_sc_successes' if e.get('success') == '1' else 'target_sc_failures'] += 1
                        sc_pending.clear()
                    if '[SE-LLSC-EVIDENCE]' in s and e.get('final') == '1':
                        if (int(e.get('pa', '0'), 0) & 0x7ffffff) == 0x40000:
                            entry['final_evidence'].append(e)
            details.append(dict(stage=stage.name, **entry))
        manifest = stage/'manifest.json'
        stages[stage.name] = dict(total=len(json.loads(manifest.read_text())) if manifest.exists() else len(records),
            completed=len(records), results=dict(Counter(r['status'] for r in records)),
            watchdog=dict(Counter(str(r.get('watchdog_status')) for r in records)), classes={
                f'TC{tc}-{mode}-{topo}': dict(rounds=sorted({r['rounds'] for r in rows}),
                    total=len(rows), results=dict(Counter(r['status'] for r in rows)),
                    watchdog=dict(Counter(str(r.get('watchdog_status')) for r in rows)))
                for (tc, mode, topo), rows in sorted(classes.items())})
    audit = dict(frozen_artifacts_unchanged=unchanged, artifact_count=len(hashes),
                 watchdog_sample_sec=5, watchdog_stall_sec=120, stages=stages, details=details)
    (args.output/'residual3-evidence.json').write_text(json.dumps(audit, indent=2)+'\n')
    print(json.dumps({k:v for k,v in audit.items() if k != 'details'}, indent=2))
    for e in details:
        if e['status'] != 'PASS':
            print('FAIL', e['stage'], e['item_id'], e['reason'])


if __name__ == '__main__':
    main()
