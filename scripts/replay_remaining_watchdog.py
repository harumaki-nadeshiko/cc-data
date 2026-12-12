#!/usr/bin/env python3
"""Read-only replay receipts; historical verdicts are never rewritten."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tests/e2e'))
from protocol_watchdog import Progress


def main():
    assert Path('/.dockerenv').exists()
    p = argparse.ArgumentParser()
    p.add_argument('--campaign', type=Path, required=True)
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    rows = json.loads((args.campaign / 'results/results.json').read_text())
    wanted = {'C1234-r0-i07-s101', 'C1234-r0-i09-s101', 'C1234-r1-i08-s202',
              'C1234-r1-i09-s202', 'C1234-r1-i10-s202', 'C1234-r1-i11-s202'}
    receipts = []
    for row in rows:
        if row['item_id'] not in wanted:
            continue
        log = Path(row['log_base'])
        guest = Path(row['guest_output'])
        config = json.loads((log / 'order_manifest_tc254.json').read_text())
        config.update(strict=True, tc=254)
        protocols = sorted(log.glob('*tc254_*/*.log'))
        guests = sorted(guest.glob('node*/simout_n*'))
        data = {str(f): f.read_text(errors='replace').splitlines() for f in protocols + guests}
        for label, files in [('guest-first', guests + protocols), ('protocol-first', protocols + guests)]:
            progress = Progress(0, expected=config)
            for f in files:
                for line in data[str(f)]:
                    progress.consume(str(f), line, 1)
            receipt = dict(item_id=row['item_id'], original_status=row['status'],
                           arrangement=label, replay_verdict=progress.finish() or 'PASS',
                           pending=len(progress.pending), thread_pending=len(progress.thread_pending),
                           confirmed_rounds=sorted(progress.tc254_confirmed))
            receipts.append(receipt)
            print(json.dumps(receipt), flush=True)
    args.output.write_text(json.dumps(receipts, indent=2) + '\n')
    return 0 if all(r['replay_verdict'] == 'PASS' for r in receipts) and len(receipts) == 12 else 1


if __name__ == '__main__':
    raise SystemExit(main())
