"""Read-only snapshots at standard work-item exits of the frozen simulator.

Counts are node-wide, including helper threads and failed attempts. CHI counts
are queue enqueues, not unique coherence transactions or CPU memory accesses.
"""
import json
from pathlib import Path
import re
import time

import m5

KINDS = {1: 'init_end', 2: 'load_end', 3: 'run_begin', 4: 'run_end',
         5: 'exit', 6: 'txn'}


class PhaseObserver:
    def __init__(self, system, node):
        self.system = system
        self.node = node
        self.started = time.monotonic()
        self.file = (Path(m5.options.outdir) / 'phase_stats.jsonl').open('w')
        self.last_tick = 0

    def counters(self):
        selected = {}
        seen = set()

        def visit(group, prefix):
            group.preDumpStats()
            for stat in group.getStats():
                name = prefix + '.' + stat.name
                if stat.id in seen:
                    continue
                if not (name.endswith('.numSyscalls') or
                        re.search(r'\.(?:req|rsp|snp|dat)(?:In|Out)\.m_msg_count$', name)):
                    continue
                seen.add(stat.id)
                stat.prepare()
                value = getattr(stat, 'value', None)
                if isinstance(value, (int, float)):
                    selected[name] = value
            for name, child in group.getStatGroups().items():
                visit(child, prefix + '.' + name)

        visit(self.system, 'system')
        return selected

    def snapshot(self, phase, commits=None):
        started = time.monotonic()
        counters = self.counters()
        insts = [int(cpu.totalInsts()) for cpu in self.system.cpu]
        row = dict(node=self.node, phase=phase, commits=commits,
                   tick=int(m5.curTick()), wall_seconds=started-self.started,
                   committed_insts=sum(insts), cpu_committed_insts=insts,
                   counters=counters,
                   chi_queue_enqueues=sum(v for k, v in counters.items()
                                          if k.endswith('.m_msg_count')),
                   syscall_calls=sum(v for k, v in counters.items()
                                     if k.endswith('.numSyscalls')))
        row['observation_wall_seconds'] = time.monotonic()-started
        self.file.write(json.dumps(row, sort_keys=True)+'\n')
        self.file.flush()
        print('P6 SNAPSHOT '+json.dumps({k: v for k, v in row.items()
                                        if k not in ('counters',)}, sort_keys=True), flush=True)
        self.last_tick = row['tick']

    def simulate(self, limit=1000000000000000):
        self.snapshot('sim_start', 0)
        deadline = m5.curTick() + limit
        while True:
            event = m5.simulate(max(1, deadline-m5.curTick()))
            if event.getCause() == 'workbegin':
                encoded = event.getCode()-0x600000
                kind = encoded & 15
                if encoded < 0 or kind not in KINDS:
                    raise RuntimeError('unexpected P6 work ID: %d' % event.getCode())
                self.snapshot(KINDS[kind], encoded >> 4)
                continue
            self.snapshot('guest_exit', None)
            return event
