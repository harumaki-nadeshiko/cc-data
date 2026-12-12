#!/usr/bin/env python3
"""Seal an explicitly stopped smoke; never promote canceled runs to DUT FAIL/PASS."""
import json
from collections import Counter
from pathlib import Path
import subprocess
import sys
import time
import phase1_artifacts as frozen


def main():
    root = Path(sys.argv[1])
    smoke = root / 'logs/smoke'
    manifest = json.loads((smoke / 'manifest.json').read_text())
    classes = json.loads((smoke / 'scope.json').read_text())['classes']
    rows = {r['item_id']: r for r in json.loads((smoke / 'results.json').read_text())}
    for r in json.loads((root / 'logs/early-tc262/results.json').read_text()):
        rows[r['item_id']] = r
    failure = 'short-tc262-ack-loss-split-ISH-ordinary-2n1s-optimized-s101'
    assert rows[failure]['status'] == 'FAIL'
    rows[failure]['reason'] = ("strict verifier MISMATCH: 'socket': ACK_DROP/ACK_DUPLICATE/LATE_CLEAR "
        "records omit socket; capacity-2/default also have ackLost=0,ackDuplicated=0,lateClearTicks=0 "
        "because fault binding exists only at sendClearReq, not silent cached-store stages")
    attempted = {}
    for path in smoke.glob('runs/*/matrix_item.json'):
        r = json.loads(path.read_text())
        attempted[r['item_id']] = r
    for item in manifest:
        name = item['item_id']
        if name not in rows:
            rows[name] = dict(item, status='STOPPED' if name in attempted else 'NOT_RUN',
                verified=False, reason='stopped at genuine FAIL gate; no strict verdict' if name in attempted
                else 'not admitted after genuine FAIL gate')
    ordered = [rows[i['item_id']] for i in manifest]
    groups = {label: dict(total=len(ids), counts=dict(Counter(rows[n]['status'] for n in ids)),
        nonpass=[{k: rows[n].get(k) for k in ('item_id', 'status', 'reason', 'log_base')}
                 for n in ids if rows[n]['status'] != 'PASS']) for label, ids in classes.items()}
    build = json.loads((smoke / 'build.json').read_text())
    final_hash = all(frozen.sha256(root / n) == d for n, d in build['artifacts'].items())
    source_hash = frozen.source_snapshot(root)['sha256'] == build['source']['sha256']
    summary = dict(total=len(ordered), counts=dict(Counter(r['status'] for r in ordered)),
        classes=groups, smoke_gate_pass=False, all_classes_green=False, full609_started=False,
        stopped_on=failure, final_artifact_hash_check='PASS' if final_hash else 'FAIL',
        # This finalizer is post-gate reporting only, explicitly listed separately.
        source_unchanged_during_simulation=source_hash, finished=time.time())
    frozen.write_json(smoke / 'failure-gate-results.json', ordered)
    frozen.write_json(smoke / 'failure-gate-summary.json', summary)
    with (smoke / 'failure-gate-nonpass.tsv').open('w') as out:
        out.write('item_id\tstatus\treason\n')
        for r in ordered:
            if r['status'] != 'PASS': out.write('%s\t%s\t%s\n' % (r['item_id'], r['status'], r['reason']))
    print(json.dumps(summary, indent=2))


if __name__ == '__main__': main()
