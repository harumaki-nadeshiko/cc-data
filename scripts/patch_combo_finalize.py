#!/usr/bin/env python3
"""Seal completion telemetry from actual run start/end receipts (no reruns)."""
import argparse
from collections import Counter
import json
from pathlib import Path
import time

def main():
    assert Path('/.dockerenv').exists()
    parser=argparse.ArgumentParser(); parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args(); out=args.output
    summary=json.loads((out/'summary.json').read_text())
    rows=json.loads((out/'results.json').read_text())
    assert len(rows)==len({r['item_id'] for r in rows})==1344
    assert all(sum(summary['by_combo'][c]['counts'].values())==192 for c in summary['by_combo'])
    assert all(summary['final_hash_check'].values())
    scheduler=json.loads((out/'scheduler.json').read_text())
    (out/'scheduler-last-sample.json').write_text(json.dumps(scheduler,indent=2)+'\n')
    elapsed=summary['elapsed_sec']
    exact_slots=sum(r['slots']*(r['finished']-r['started']) for r in rows)
    exact_ram=sum(r['ram_gib']*(r['finished']-r['started']) for r in rows)
    scheduler.update(active=0,pending=0,used_slots=0,used_ram_gib=0,
        elapsed_sec=elapsed,completion_receipts=1344,
        run_slot_seconds=exact_slots,run_ram_gib_seconds=exact_ram,
        receipt_slot_utilization=exact_slots/(elapsed*scheduler['slots']),
        final_telemetry_source='all 1344 actual started/finished receipts; last sample retained separately')
    (out/'scheduler.json').write_text(json.dumps(scheduler,indent=2,sort_keys=True)+'\n')
    print(json.dumps(dict(status='SEALED',completed=len(rows),counts=summary['counts'],
        campaign_sec=elapsed,receipt_slot_utilization=scheduler['receipt_slot_utilization']),indent=2))

if __name__=='__main__':main()
