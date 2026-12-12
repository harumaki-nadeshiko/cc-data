#!/usr/bin/env python3
"""Summarize real SE evidence, retain failures and checksum the archived artifacts."""
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys

assert Path('/.dockerenv').exists(), 'Docker-only'
root = Path(__file__).resolve().parents[2]
dest = root / 'apps/mysql_dsm/evidence/se-20261109'
dest.mkdir(parents=True, exist_ok=True)
previous = dest / 'summary.json'
summary = json.loads(previous.read_text()).get('summary', {}) if previous.exists() else {}
for arg in sys.argv[1:]:
    source = Path(arg).resolve()
    target = dest / source.name
    target.mkdir(exist_ok=True)
    result = json.loads((source / 'result.json').read_text())
    for path in source.iterdir():
        if path.is_file() and path.suffix in ('.json', '.tsv', '.sql', '.log'):
            shutil.copy2(path, target / path.name)
    for node in source.glob('n[0-9]'):
        (target / node.name).mkdir(exist_ok=True)
        for path in node.iterdir():
            if path.is_file() and path.suffix in ('.err', '.tsv'):
                shutil.copy2(path, target / node.name / path.name)
    stages = []
    for stage in result.get('stages', []):
        name = stage['stage']
        sim, archived = source / name, target / name
        archived.mkdir(exist_ok=True)
        for file in ('sim.log', 'p5.log', 'p5.err', 'stats.txt', 'p5-config.json', 'config.ini', 'syscalls.allow'):
            path = sim / file
            if path.exists():
                # Full P3 trace can be large; stream into gzip (no result filtering).
                if file == 'sim.log':
                    import gzip
                    with path.open('rb') as src, gzip.open(archived / 'sim.log.gz', 'wb') as dst:
                        shutil.copyfileobj(src, dst)
                else:
                    shutil.copy2(path, archived / file)
        text = (sim / 'sim.log').read_text(errors='replace')
        stats = (sim / 'stats.txt').read_text() if (sim / 'stats.txt').exists() else ''
        active = []
        for match in re.finditer(r'^system\.cpu(\d+)\.commitStats0.numInsts\s+(\d+)', stats, re.M):
            if int(match[2]):
                active.append(int(match[1]))
        end = re.findall(r'P5-SE-EXIT.* tick (\d+)', text)
        if not end:
            end = re.findall(r'Program aborted at tick (\d+)', text)
        devices = [s for s in text.splitlines() if '[P3-DEVICE] ' in s]
        stage_summary = dict(stage=name, returncode=stage.get('returncode'), wall=stage.get('wall_seconds'),
                             tick=int(end[-1]) if end else None, device=len(devices),
                             fsync=sum(' op=fsync ' in s for s in devices),
                             max_device_depth=max([int(m[1]) for s in devices
                                                   if (m := re.search(r'peak=(\d+)', s))] or [0]),
                             last_device=devices[-1] if devices else None,
                             contexts_with_instructions=len(set(active)), context_ids=sorted(set(active)),
                             expected_faccessat2_probes=text.count('unknown syscall=439'),
                             unexpected_denials=[s for s in text.splitlines() if
                                ('P3-MANIFEST-DENY' in s or 'P3-ENOSYS' in s) and 'unknown syscall=439' not in s])
        sample_count = peak_live = peak_active = 0
        for line in text.splitlines():
            if '[P3-THREAD-SAMPLE]' in line:
                peak_live = max(peak_live, sample_count); sample_count = 0
            if '[P3-THREAD]' in line and (' status=0 ' in line or ' status=1 ' in line):
                sample_count += 1
        stage_summary['sampled_peak_live_threads'] = max(peak_live, sample_count) if peak_live else None
        stages.append(stage_summary)
    summary[source.name] = dict(passed=result['passed'], arm_sha256=result['arm_sha256'],
                               gem5_sha256=result['gem5_sha256'], stages=stages,
                               verification=result.get('verification'), error=result.get('error'))
for name in ('arm-build.json', 'arm-build.log'):
    shutil.copy2(root / 'build/mysql_dsm' / name, dest / name)
for name in ('thread-probe', 'thread-probe-dynamic'):
    (dest / name).mkdir(exist_ok=True)
    for file in ('guest.log', 'guest.err', 'stats.txt', 'config.ini'):
        shutil.copy2(root / 'build/mysql_dsm' / name / file, dest / name / file)
manifest = dict(summary=summary, source_sha256={
    str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
    for path in (root / 'apps/mysql_dsm').iterdir() if path.is_file()
})
rootfs = root / 'apps/phase3/transparent/mysql-rootfs'
manifest['runtime_sha256'] = {
    str(path.relative_to(rootfs)): hashlib.sha256(path.read_bytes()).hexdigest()
    for pattern in ('**/ld-linux-aarch64.so.1', '**/libc.so.6', '**/libstdc++.so.6',
                    '**/libgcc_s.so.1', '**/libpthread.so.0')
    for path in rootfs.glob(pattern) if path.is_file()
}
manifest['evidence_sha256'] = {
    str(path.relative_to(dest)): hashlib.sha256(path.read_bytes()).hexdigest()
    for path in dest.rglob('*') if path.is_file() and path.name != 'summary.json'
}
(dest / 'summary.json').write_text(json.dumps(manifest, indent=2) + '\n')
print(json.dumps({name: dict(passed=data['passed'], stages=[
    {k: stage[k] for k in ('stage', 'tick', 'wall', 'device', 'fsync', 'sampled_peak_live_threads')}
    for stage in data['stages']]) for name, data in summary.items()}, indent=2))
