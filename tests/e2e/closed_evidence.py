"""Closed dependency DAG: compact in-memory CSR and nonrecursive O(V+E) DFS.

No SQL per vertex/edge and no filesystem-backed graph/stack. The caller's AS
limit covers sorting, CSR construction, labels and the DFS, not just page cache.
"""
from array import array
import json
import os
from pathlib import Path
import resource
import time
import tempfile


class ToolingError(RuntimeError):
    pass


def memory_limit(max_rss_mib=None):
    """RLIMIT_AS is stricter than an RSS limit; never raise an existing limit."""
    mib = int(max_rss_mib if max_rss_mib is not None else
              os.environ.get('EP_CHECKER_MAX_RSS_MIB', '768'))
    if mib <= 0:
        raise ToolingError('max-rss-mib must be positive')
    soft, hard = resource.getrlimit(resource.RLIMIT_AS)
    limit = min([mib * 2**20] + [v for v in (soft, hard) if v != resource.RLIM_INFINITY])
    resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
    return limit


def disk_directory(path=None):
    """Reject tmpfs/ramfs (including a bind mount of one), before any spill."""
    root = Path(path or os.environ.get('TMPDIR', tempfile.gettempdir())).resolve(strict=True)
    mounts = []
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        left, right = line.split(' - ', 1)
        mount = left.split()[4].replace('\\040', ' ').replace('\\134', '\\')
        if root == Path(mount) or Path(mount) in root.parents:
            mounts.append((len(mount), right.split()[0]))
    if mounts and max(mounts)[1] in ('tmpfs', 'ramfs'):
        raise ToolingError('tmpfs/ramfs is forbidden for checker spill: ' + str(root))
    return str(root)


def progress(phase, count):
    path = os.environ.get('EP_CHECKER_PROGRESS')
    if path:
        target = Path(path)
        temporary = target.with_suffix('.tmp')
        temporary.write_text(json.dumps(dict(phase=phase, count=count,
                                            monotonic=time.monotonic())))
        temporary.replace(target)


class DependencyGraph:
    def __init__(self, db=None):
        # db is accepted for source compatibility, but never used.
        self.labels = bytearray()
        self.label_offsets = array('Q', [0, 0])  # vertex zero is unused
        self.times = []
        self.sources, self.targets = array('I'), array('I')
        self.n = 0

    def vertex(self, label, pos=None):
        self.n += 1
        if self.n >= 2**32:
            raise ToolingError('CSR vertex address space exhausted; inconclusive')
        self.labels.extend(label.encode('utf-8'))
        self.label_offsets.append(len(self.labels))
        if pos is not None:
            self.times.append((*pos, self.n))
        if self.n % 4096 == 0:
            progress('dependency-build', self.n)
        return self.n

    def label(self, vertex):
        return self.labels[self.label_offsets[vertex]:self.label_offsets[vertex + 1]].decode('utf-8')

    def edge(self, src, dst, reason):
        self.sources.append(src)
        self.targets.append(dst)

    def ordered(self):
        # Equal timestamps remain a bucket, NOT an arbitrary total ordering.
        self.times.sort()
        previous = bucket = None
        for tick, seq, vertex in self.times:
            if bucket != (tick, seq):
                before = self.vertex('time-before:' + str((tick, seq)))
                after = self.vertex('time-after:' + str((tick, seq)))
                if previous is not None:
                    self.edge(previous, before, '(tick,eventSeq)')
                previous, bucket = after, (tick, seq)
            self.edge(before, vertex, 'timestamp bucket')
            self.edge(vertex, after, 'timestamp bucket')
        self.times.clear()

    def check(self):
        n = self.n
        offsets = array('Q', [0]) * (n + 2)
        for src in self.sources:
            offsets[src + 1] += 1
        for i in range(1, n + 2):
            offsets[i] += offsets[i - 1]
        cursor = array('Q', offsets)
        adjacent = array('I', [0]) * len(self.targets)
        for src, dst in zip(self.sources, self.targets):
            adjacent[cursor[src]] = dst
            cursor[src] += 1
        self.sources, self.targets = array('I'), array('I')
        # Parallel edges are harmless: each is scanned once, exactly the same
        # reachability/cycle relation as the former INSERT OR IGNORE table.
        color = bytearray(n + 1)
        stack = array('I')
        visited = 0
        for root in range(1, n + 1):
            if color[root]:
                continue
            color[root] = 1
            stack.append(root)
            cursor[root] = offsets[root]
            while stack:
                vertex = stack[-1]
                at = cursor[vertex]
                if at == offsets[vertex + 1]:
                    color[vertex] = 2
                    stack.pop()
                    visited += 1
                    if visited % 4096 == 0:
                        progress('dependency-dfs', visited)
                    continue
                child = adjacent[at]
                cursor[vertex] += 1
                if color[child] == 1:
                    output = Path(os.environ.get('EP_CHECKER_CYCLE',
                        str(Path(disk_directory()) / ('checker-dependency-cycle-%d.jsonl' % os.getpid())))).resolve()
                    disk_directory(output.parent)
                    with output.open('w') as stream:
                        start = stack.index(child)
                        for i in range(start, len(stack)):
                            stream.write(json.dumps(self.label(stack[i])) + '\n')
                        stream.write(json.dumps(self.label(child)) + '\n')
                    raise ValueError('dependency cycle (fence return before child/snapshot); exact cycle path: ' + str(output))
                if color[child] == 0:
                    color[child] = 1
                    stack.append(child)
                    cursor[child] = offsets[child]
        progress('dependency-complete', visited)


MAX_GROUP_BYTES = 16 * 1024 * 1024


def bounded_group(events):
    """One retired identity/window only; oversize tooling is never a DUT verdict."""
    result, size = [], 0
    for event in events:
        size += len(json.dumps(event))
        if size > MAX_GROUP_BYTES:
            raise ToolingError('active evidence window exceeds 16 MiB; inconclusive')
        result.append(event)
    return result
