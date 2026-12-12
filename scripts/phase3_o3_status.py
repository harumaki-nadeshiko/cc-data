#!/usr/bin/env python3
"""Summarize bounded evidence; does not equate advancing ticks with progress."""
import json
from pathlib import Path
import re
import sys

root = Path(__file__).resolve().parents[1]
for out in sorted((root/'apps/phase3/transparent-evidence/o3-diagnose').iterdir()):
    if not out.is_dir():
        continue
    if len(sys.argv)>1 and out.name not in sys.argv[1:]:
        continue
    path = out/'server.log'
    if not path.exists():
        continue
    text = path.read_text(errors='replace')
    device = re.findall(r'^\[P3-DEVICE\].*', text, re.M)
    samples = text.split('[P3-THREAD-SAMPLE]')
    clones = re.findall(r'^\[P3-CLONE\].*', text, re.M)
    err = root/('apps/phase3/transparent/mysql-rootfs/tmp/p3-diag-'+out.name+'.err')
    stats = out/'server/stats.txt'
    print(json.dumps(dict(tag=out.name, device_ops=len(device),
        last_device=device[-1:] or None, clone_count=len(clones), last_clones=clones[-5:],
        error=err.read_text(errors='replace') if err.exists() else '',
        last_sample='\n'.join(x for x in samples[-1].splitlines() if (x.startswith(' tick=') or (x.startswith('[P3-THREAD]') and 'status=0 ' in x)))[:16000] if len(samples)>1 else None,
        stats=re.findall(r'^(?:simSeconds|simInsts|hostSeconds|simTicks)\s+\S+',stats.read_text(),re.M)[-4:] if stats.exists() else [],
        result={k:v for k,v in json.loads((out/'result.json').read_text()).items() if k not in ('command','client_command','ready_error')} if (out/'result.json').exists() else None),indent=2))
