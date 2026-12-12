#!/usr/bin/env python3
"""Resume targeted verification without rebuilding or rerunning passed cases."""
import concurrent.futures
import json
import os
import pathlib
import sys
import time
from llsc_unified_gate import ROOT, BASE, run


def main():
    if not pathlib.Path('/.dockerenv').exists():
        raise SystemExit('Docker required')
    # Already-running original scheduler owns its own paths. Only retry the
    # four pre-ROI Unix-socket path failures after fixing the short IPC path.
    retry=[dict(nodes=2,tc=tc,arm='optimized',rounds=1000,repeat=1,group='regression')
           for tc in (249,253,246,2)]
    original=BASE/'results.json'
    for _ in range(1440):
        data=json.loads(original.read_text()) if original.exists() else []
        if len(data)>=26:
            break
        time.sleep(5)
    else:
        raise SystemExit('original bounded gate did not finish')
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(run,retry))
    (BASE/'retry_results.json').write_text(json.dumps(results,indent=2))
    by_key={tuple(r[k] for k in ('group','nodes','tc','arm','repeat')):r for r in data+results}
    merged=list(by_key.values())
    (BASE/'merged_results.json').write_text(json.dumps(merged,indent=2))
    return int(any(r['status']!='PASS' for r in merged))


if __name__=='__main__':
    raise SystemExit(main())
