"""Docker-only exact continuation evidence; never relabel a failed receipt."""
import json
import re
import struct
import subprocess
from pathlib import Path

assert Path('/.dockerenv').exists()
ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT/'build/tigon'
names = ['sim-1n-1794135548241691173', 'sim-1n-1794136031041729693',
         'sim-1n-1794136183277903932', 'sim-1n-1794137189013630669',
         'sim-1n-1794140176565953204', 'sim-2n-1794139698393262051',
         'sim-2n-1794140424953691587', 'sim-1n-1794140863358084271',
         'sim-1n-1794141805727637620', 'sim-2n-1794142448986336865',
         'sim-1n-1794143447045791927']
summary = {}
for name in names:
    folder = OUT/name
    receipt = json.loads((folder/'result.json').read_text())
    nodes = {}
    for n in range(receipt['nodes']):
        log = (folder/('gem5-%d.log'%n)).read_text(errors='replace')
        guest = (folder/('node%d'%n)/'guest.log').read_text(errors='replace')
        err = (folder/('node%d'%n)/'guest.err').read_text(errors='replace')
        states = re.findall(r'\[ORDER-STATE\].*',log)
        ticks = re.findall(r'DSM SIM EXIT .*tick (\d+)',log)
        stats = (folder/('node%d'%n)/'stats.txt').read_text(errors='replace')
        sim = re.findall(r'^simSeconds\s+([0-9.e+-]+)', stats, re.M)
        wal = folder/('wal%d_group_commit.txt'%n)
        nodes[n] = dict(guest_exit_ticks=ticks, sim_seconds=sim,
            final_order=states[-1] if states else None,
            wal_bytes=wal.stat().st_size if wal.exists() else 0,
            transaction_lines=[s for s in guest.splitlines() if 'P6 TXN' in s],
            business_evidence=[s for s in err.splitlines() if any(x in s for x in (
                'consistency check passed', 'Coordinator exits', '] commit:', 'Disk Sync Stats:', 'Dispatcher exits'))],
            device_evidence=[s for s in log.splitlines() if '[P3-' in s and any(x in s for x in ('SYNC','WRITE','fdatasync','fsync'))],
            panics=[s for s in log.splitlines() if 'panic:' in s or 'fatal:' in s])
    summary[name] = dict(passed=receipt['passed'], checks=receipt['checks'], nodes=nodes,
        wall_seconds=receipt['elapsed_seconds'], sha256=receipt['sha256'], commands=receipt['commands'])
gdb = (OUT/'sim-1n-1794136031041729693/gem5-0.log').read_text()
summary['zero_instruction_root_cause'] = dict(pc='0x5622e4', expected_word='0xa9bd7bfd',
    expected_bytes='fd 7b bd a9', observed_word='0x00000000',
    cpu=0, thread=0, context=0, tick=568057500,
    function='google::ParseCommandLineFlags(int*, char***, bool)',
    aliases=[s for s in gdb.splitlines() if s.startswith(('ALIAS ', 'FAULT_TRANSLATION '))],
    fix='P6 benchmark configuration uses loader allocation; no manual unreserved defer_map PAs',
    gem5_patch=False)
(OUT/'continuation-summary.json').write_text(json.dumps(summary, indent=2)+'\n')
for name in names:
    row = summary[name]
    print(name, 'receipt_PASS' if row['passed'] else 'NONPASS', row['wall_seconds'],
          [(n,v['guest_exit_ticks'],v['wal_bytes']) for n,v in row['nodes'].items()])
print('Evidence:', OUT/'continuation-summary.json')
