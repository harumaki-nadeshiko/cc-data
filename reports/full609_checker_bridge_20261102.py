"""Bridge only genuine native event-counter progress to the scheduler clock."""
import json
from pathlib import Path
import time

ROOT = Path('/work/logs/full609-streaming-20261102')
seen = {}
while True:
    for p in list((ROOT/'runs').glob('*/streaming/progress.json')):
        try:
            native = json.loads(p.read_text())
            counters = tuple(native.get(k, 0) for k in ('events','fences','members','spills'))
            if seen.get(str(p)) == counters:
                continue
            seen[str(p)] = counters
            target = p.parent.parent/'checker-progress.json'
            row = dict(phase='streaming-native-counter-bridge', count=native.get('events',0),
                       monotonic=time.monotonic(), native=native, source=str(p),
                       rule='renew only when native counters change; no tick/RSS heartbeat')
            tmp = target.with_suffix('.bridge.tmp')
            tmp.write_text(json.dumps(row))
            tmp.replace(target)
        except (OSError, ValueError):
            pass
    if (ROOT/'final-hash-check.json').exists():
        break
    time.sleep(1)
