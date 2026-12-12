"""Fail-closed Phase1 architecture/evidence checker; public verify returns a triple.

Guest summaries are cross-checked against exact tuples and simulator histories.
No observed topology, workload PASS string, retry, tick, or empty Home can stand
in for missing evidence. Existing M1/M2 dispatch and checkers remain independent.
"""
import collections
from array import array
import hashlib
import importlib.util
import json
import itertools
import os
import pathlib
import re
import types
import sqlite3
import tempfile
from collections.abc import Sequence, Mapping

from litmus.scope_reference import full_cycle_covered
from fence_evidence import reassemble
from order_evidence import Decoder
from closed_evidence import (DependencyGraph, ToolingError, bounded_group, progress,
                             disk_directory, memory_limit)


ROOT = pathlib.Path(__file__).parent / 'litmus'
TABLE = json.loads((ROOT / 'outcomes.json').read_text())
PIN = json.loads((ROOT / 'model.json').read_text())
SUPPORTED = {254, 256, 257, 258, 259, 260, 261, 262, 263, 264}


def scratch_root():
    root = os.environ.get('EP_CHECKER_SCRATCH_ROOT', os.environ.get('EP_ORDER_EVIDENCE_ROOT'))
    root = disk_directory(root)
    # Only the event spool/external sorter uses disk. The DAG never does.
    os.environ['SQLITE_TMPDIR'] = root
    os.environ['TMPDIR'] = root
    return root


def fields(line):
    return dict(re.findall(r'([A-Za-z_][A-Za-z_0-9]*)=([^\s]+)', line))


def number(e, name):
    value = str(e[name])
    return int(value, 16) if value.lower().startswith(('0x', '-0x')) else int(value)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def key(e, *names):
    values = tuple(e[n] for n in names)
    require(all(str(v) not in ('', 'unknown', '-') for v in values), 'incomplete identity ' + str(names))
    return values


def csv(value):
    return set() if str(value) in ('', '-', 'none') else set(str(value).split(','))


def position(e):
    return number(e, 'tick'), number(e, 'eventSeq')


def indexed(events, names, label):
    result = {}
    for e in events:
        identity = key(e, *names)
        require(identity not in result, 'duplicate ' + label + ' ' + str(identity))
        result[identity] = e
    return result


def complete_rounds(events, rounds, field='round', label='round'):
    if isinstance(events, Records):
        query = "SELECT CAST(json_extract(payload,?) AS INTEGER) FROM events WHERE tag=? ORDER BY 1"
        count = 0
        for value, in events.db.execute(query, ('$.' + field, events.tag)):
            require(value == count, 'missing/extra ' + label)
            count += 1
        require(count == rounds, 'missing/extra ' + label)
        return
    found = indexed(events, (field,), label)
    require({int(k[0]) for k in found} == set(range(rounds)), 'missing/extra ' + label)
    return found


def model_errors(receipt=None):
    """Validate the immutable model/program/table binding; absent herd is a gate."""
    default = ROOT.parents[2] / 'build/m1/litmus/model-verification.json'
    path = pathlib.Path(receipt or os.environ.get('PHASE1_HERD_RECEIPT', str(default)))
    if not path.exists():
        return ['pinned herd model UNVERIFIED: missing model-verification.json']
    try:
        data = json.loads(path.read_text())
        require(data['status'] == 'VERIFIED' and data['model_id'] == PIN['model_id'] and
                data['commit'] == PIN['commit'] and
                data['model_git_blob_sha1'] == PIN['model_git_blob_sha1'], 'model receipt pin mismatch')
        require(data['table_sha256'] == hashlib.sha256((ROOT / 'outcomes.json').read_bytes()).hexdigest(),
                'outcome table changed after model verification')
        require(bool(data['dependencies']) and bool(data['herd_binary_sha256']), 'missing model/executable hashes')
        expected_names = {'tc%s-%s.litmus' % (tc, v) for tc in TABLE['programs'] for v in TABLE['variants']}
        require(set(data['programs']) == expected_names, 'incomplete model program coverage')
        for name in expected_names:
            entry = data['programs'][name]
            require(entry['sha256'] == hashlib.sha256((ROOT / 'programs' / name).read_bytes()).hexdigest(),
                    'assembly changed after model verification: ' + name)
            tc, variant = name[2:-7].split('-', 1)
            expected = TABLE['programs'][tc]['relaxed' if variant == 'relaxed' else 'ordered']
            require(set(map(tuple, entry['states'])) == set(map(tuple, expected)), 'model receipt state mismatch')
        # One official model gate owns provenance and raw stdout parsing. This
        # read-only validator performs no subprocess/build/model execution.
        gate_path = ROOT.parents[2] / 'scripts/phase1_herd_gate.py'
        spec = importlib.util.spec_from_file_location('_phase1_herd_evidence', gate_path)
        gate = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(gate)
        require(path.name == 'model-verification.json', 'model receipt basename mismatch')
        try:
            gate.verify_receipt(types.SimpleNamespace(litmus_dir=ROOT, output=path.parent))
        except gate.GateError as error:
            raise ValueError(str(error)) from error
        return []
    except (OSError, KeyError, TypeError, ValueError, ImportError) as error:
        return ['invalid model receipt: ' + str(error)]


def allowed_outcomes(tc, variant, domain, role_nodes, location_nodes=None):
    program = TABLE['programs'][str(tc)]
    require(variant in TABLE['variants'], 'unknown litmus variant')
    require(domain == 'split-ISH' or (domain == 'wide-ISH' and variant in ('dmb-ish', 'dsb-ish')),
            'configuration is not one of the ten frozen litmus configurations')
    ordered = full_cycle_covered(variant, domain, role_nodes, location_nodes)
    return set(map(tuple, program['ordered' if ordered else 'relaxed']))


class Records(Sequence):
    """Repeatable disk-backed events; no raw-line/dict double copy."""
    def __init__(self, db, tag, chunks=None):
        self.db, self.tag, self.chunks = db, tag, chunks

    def decode(self, payload):
        e = json.loads(payload)
        if '_checker_chunk' in e:
            offset, size = e.pop('_checker_chunk')
            self.chunks.seek(offset)
            e['accesses'] = self.chunks.read(size).decode('utf-8')
        return e

    def __iter__(self):
        for payload, in self.db.execute('SELECT payload FROM events WHERE tag=? ORDER BY id', (self.tag,)):
            yield self.decode(payload)

    def __len__(self):
        return self.db.execute('SELECT count(*) FROM events WHERE tag=?', (self.tag,)).fetchone()[0]

    def __getitem__(self, index):
        if isinstance(index, slice):
            return list(self)[index]
        if index < 0:
            index += len(self)
        row = self.db.execute('SELECT payload FROM events WHERE tag=? ORDER BY id LIMIT 1 OFFSET ?',
                              (self.tag, index)).fetchone()
        if row is None:
            raise IndexError(index)
        return self.decode(row[0])

    def __add__(self, other):
        return list(self) + list(other)


class DiskAliases(Mapping):
    def __init__(self, db):
        self.db = db
        self.cache = collections.OrderedDict()
        db.execute('CREATE TABLE aliases(sid TEXT PRIMARY KEY, identity TEXT)')

    def __getitem__(self, sid):
        if sid in self.cache:
            self.cache.move_to_end(sid)
            return self.cache[sid]
        row = self.db.execute('SELECT identity FROM aliases WHERE sid=?', (sid,)).fetchone()
        if row is None:
            raise KeyError(sid)
        identity = tuple(json.loads(row[0]))
        self.remember(sid, identity)
        return identity

    def remember(self, sid, identity):
        self.cache[sid] = identity
        self.cache.move_to_end(sid)
        if len(self.cache) > 4096:
            self.cache.popitem(last=False)

    def __setitem__(self, sid, identity):
        self.db.execute('INSERT OR REPLACE INTO aliases VALUES(?,?)', (sid, json.dumps(identity)))
        self.remember(sid, identity)

    def __iter__(self):
        return (row[0] for row in self.db.execute('SELECT sid FROM aliases'))

    def __len__(self):
        return self.db.execute('SELECT count(*) FROM aliases').fetchone()[0]


class DiskGroups(Mapping):
    """External identity sort; only the current retired identity is materialized."""
    def __init__(self, t, tag, names, predicate=lambda e: True):
        self.db = t.db
        self.table = 'groups_' + str(t.group_serial)
        t.group_serial += 1
        self.db.execute('CREATE TABLE ' + self.table + '(identity TEXT,eid INTEGER)')
        for eid, payload in self.db.execute('SELECT id,payload FROM events WHERE tag=? ORDER BY id', (tag,)):
            e = json.loads(payload)
            if predicate(e):
                self.db.execute('INSERT INTO ' + self.table + ' VALUES(?,?)', (json.dumps(key(e, *names)), eid))
        self.db.execute('CREATE INDEX ' + self.table + '_key ON ' + self.table + '(identity,eid)')

    def __iter__(self):
        return (tuple(json.loads(row[0])) for row in self.db.execute(
            'SELECT DISTINCT identity FROM ' + self.table + ' ORDER BY identity'))

    def __len__(self):
        return self.db.execute('SELECT count(DISTINCT identity) FROM ' + self.table).fetchone()[0]

    def __getitem__(self, identity):
        return bounded_group(json.loads(row[0]) for row in self.db.execute(
            'SELECT e.payload FROM ' + self.table + ' g JOIN events e ON e.id=g.eid WHERE identity=? ORDER BY g.eid',
            (json.dumps(identity),)))


def fence_prefix_counts(t, histories, accesses):
    """Merge access/cut keys once. No COUNT(seq<=cut), bisect, or F*N scan."""
    ordered = sorted([(a[:-1], number(e, 'orderSeq'), 0, e, None, None, None)
                      for a, e in accesses.items()] +
                     [(fid[:-1], number(e, 'cutSeq'), 1, None, fid, e['domain'], e['accessClass'])
                      for fid, h in histories.items() for e in h if e['phase'] == 'BEGIN'],
                     key=lambda row: row[:3])
    current, counts, result = None, None, {}
    for stream, seq, is_cut, payload, fid, domain, access_class in ordered:
        if stream != current:
            current, counts = stream, collections.Counter()
        if is_cut:
            n = counts[(domain, access_class)]
            result[fid] = n
        else:
            e = payload
            for domain in ('ish', 'osh', 'sy'):
                if domain == 'ish' and t.config['domain'] == 'split-ISH' and e['targetNode'] != e['node']:
                    continue
                for access_class in ('all', 'ld', 'st'):
                    if access_class == 'ld' and e['kind'] not in ('load', 'atomic'):
                        continue
                    if access_class == 'st' and e['kind'] not in ('store', 'atomic'):
                        continue
                    counts[(domain, access_class)] += 1
    return result


class FenceWindow:
    """One producer generation, consumed once after the real-disk stream sort."""
    def __init__(self, trace, records):
        self.config, self.tc = trace.config, trace.tc
        self.nodes, self.sockets = trace.nodes, trace.sockets
        self.rounds = trace.rounds
        self.evidence_scope = getattr(trace, 'evidence_scope', 'all')
        self.records = records

    def get(self, tag):
        return self.records.get(tag, ())


class PackedEvent(Mapping):
    __slots__ = ('table', 'index')

    def __init__(self, table, index):
        self.table, self.index = table, index

    def __getitem__(self, name):
        codes, values, _ = self.table.columns[name]
        code = codes[self.index]
        if not code:
            raise KeyError(name)
        return values[code]

    def __iter__(self):
        return (name for name, (codes, _, _) in self.table.columns.items() if codes[self.index])

    def __len__(self):
        return sum(1 for _ in self)


class PackedEvents(Sequence):
    """Column-coded event strings, not millions of Python dictionaries.

    All fields/strings are retained exactly. Missing values have code zero.
    The input vocabulary maps are released before checking the stream.
    """
    def __init__(self):
        self.columns, self.count = {}, 0

    def append(self, event):
        for name in event:
            if name not in self.columns:
                self.columns[name] = (array('I', [0]) * self.count, [None], {})
        for name, (codes, values, vocabulary) in self.columns.items():
            if name not in event:
                codes.append(0)
                continue
            value = event[name]
            code = vocabulary.get(value)
            if code is None:
                code = len(values)
                values.append(value)
                vocabulary[value] = code
            codes.append(code)
        self.count += 1

    def freeze(self):
        for _, _, vocabulary in self.columns.values():
            vocabulary.clear()

    def __len__(self):
        return self.count

    def __getitem__(self, index):
        if not 0 <= index < self.count:
            raise IndexError(index)
        return PackedEvent(self, index)


class StreamAccesses(Mapping):
    """Numeric row index; never retain ACCESS_ID tuple/dict per retired access."""
    def __init__(self, events, stream):
        self.events, self.stream, self.rows = events, stream, {}
        for i, e in enumerate(events):
            seq = e['orderSeq']
            require(seq not in self.rows, 'duplicate architectural access ' + str(stream + (seq,)))
            self.rows[seq] = i

    def __getitem__(self, identity):
        if identity[:-1] != self.stream:
            raise KeyError(identity)
        return self.events[self.rows[identity[-1]]]

    def __iter__(self):
        return (self.stream + (seq,) for seq in self.rows)

    def __len__(self):
        return len(self.rows)


class StreamChildren:
    """Linked row chains, not a Python tuple/list/event for every child."""
    def __init__(self, events, stream):
        self.events, self.stream, self.heads = events, stream, {}
        self.next = array('i')
        for i, e in enumerate(events):
            seq = e['orderSeq']
            self.next.append(self.heads.get(seq, -1))
            self.heads[seq] = i

    def __getitem__(self, identity):
        if identity[:-1] != self.stream:
            return []
        row = self.heads.get(identity[-1], -1)
        result = []
        while row != -1:
            result.append(self.events[row])
            row = self.next[row]
        result.reverse()
        return result


class StreamFences:
    """One sequential SQL cursor for all fence identities of a stream."""
    def __init__(self, rows, chunks):
        self.rows, self.chunks = rows, chunks

    def items(self):
        def decoded():
            for row in self.rows:
                e = json.loads(row[4])
                if '_checker_chunk' in e:
                    offset, size = e.pop('_checker_chunk')
                    self.chunks.seek(offset)
                    e['accesses'] = self.chunks.read(size).decode('utf-8')
                yield e
        events = decoded()
        for fid, group in itertools.groupby(events, lambda e: key(e, *FENCE_ID)):
            yield fid, reassemble_stream(group)


def reassemble_stream(events):
    # Reassembly checks every chunk/descriptor/member. Only one fence's actual
    # serialization is live, including a maliciously large single snapshot.
    from fence_evidence import Snapshots
    assembler, result = Snapshots(), []
    for e in events:
        value = assembler.consume(e)
        if value is not None:
            result.append(value)
    require(not assembler.pending, 'incomplete fence snapshot chunks')
    return result


def fence_windows(t):
    if not hasattr(t, 'db'):
        yield t
        return
    # The external sort is O(N log N). No point SELECT per fence, access or
    # child: each JSON payload is read/decode once per producer generation.
    names = ','.join("json_extract(payload,'$.%s')" % n for n in STREAM)
    query = '''SELECT %s,payload,tag FROM events
        WHERE tag IN ('ORDER-ACCESS','ORDER-OBLIGATION','ORDER-SCOPE','ORDER-INJECT')
        ORDER BY 1,2,3,4,id''' % names
    rows = t.db.execute(query)
    fence_rows = t.db.execute('SELECT ' + names + ",payload FROM events WHERE tag='ORDER-FENCE'"
        " AND json_extract(payload,'$.phase') IS NOT NULL AND json_extract(payload,'$.fenceId') IS NOT NULL"
        " ORDER BY 1,2,3,4,json_extract(payload,'$.fenceId'),id")
    begin_rows = t.db.execute('SELECT ' + names + ",payload FROM events WHERE tag='ORDER-FENCE'"
        " AND json_extract(payload,'$.phase')='BEGIN' AND json_extract(payload,'$.fenceId') IS NOT NULL"
        " ORDER BY 1,2,3,4,id")
    groups = [iter(itertools.groupby(cursor, lambda row: row[:4]))
              for cursor in (rows, fence_rows, begin_rows)]
    current = [next(g, None) for g in groups]
    while any(g is not None for g in current):
        stream = min((g[0] for g in current if g is not None),
                     key=lambda values: tuple('' if v is None else v for v in values))
        records = collections.defaultdict(PackedEvents)
        group = current[0][1] if current[0] and current[0][0] == stream else ()
        for row in group:
            e, tag = json.loads(row[4]), row[5]
            if tag == 'ORDER-FENCE' and not ('phase' in e and 'fenceId' in e):
                continue
            if tag == 'ORDER-SCOPE' and e.get('phase') != 'SNAPSHOT':
                continue
            records[tag].append(e)
        for entries in records.values():
            entries.freeze()
        # BEGIN descriptors are small; never retain all cumulative snapshots.
        begins = [json.loads(row[4]) for row in current[2][1]] if current[2] and current[2][0] == stream else []
        window = FenceWindow(t, records)
        window.stream = stream
        window.histories = StreamFences(current[1][1] if current[1] and current[1][0] == stream else (),
                                       getattr(t, 'chunks', None))
        window.begins = begins
        yield window
        for i, g in enumerate(current):
            if g and g[0] == stream:
                current[i] = next(groups[i], None)


class Trace:
    def __del__(self):
        self.close()

    def close(self):
        if hasattr(self, 'chunks'):
            self.chunks.close()
            del self.chunks
        if hasattr(self, 'db'):
            self.db.close()
            del self.db
        if hasattr(self, '_store'):
            try:
                if os.environ.get('EP_CHECKER_KEEP_SPOOL') == '1':
                    self._store._finalizer.detach()
                else:
                    self._store.cleanup()
            except FileNotFoundError:
                pass
            del self._store

    def __init__(self, tc, lines, manifest=None):
        self.tc = tc
        self.group_serial = 0
        reuse = os.environ.get('EP_CHECKER_REUSE_SPOOL')
        if reuse:
            store = pathlib.Path(disk_directory(reuse))
            metadata = json.loads((store / 'closed-spool.json').read_text())
            require(metadata['tc'] == tc, 'spool testcase mismatch')
            lines = ()
        else:
            self._store = tempfile.TemporaryDirectory(prefix='order-check-', dir=scratch_root())
            store = pathlib.Path(self._store.name)
        self.db = sqlite3.connect(str(store / 'events.db'))
        self.chunks = open(str(store / 'snapshot-members.bin'), 'r+b' if reuse else 'w+b')
        self.db.execute('PRAGMA cache_size=-8192')
        self.db.execute('PRAGMA temp_store=FILE')
        self.db.execute('PRAGMA mmap_size=0')
        self.db.execute('PRAGMA journal_mode=OFF')
        self.db.execute('PRAGMA synchronous=OFF')
        # Large CREATE INDEX/external sorts can legitimately take >120 seconds.
        # Report completed SQLite VM work, not a blind heartbeat: every callback
        # represents another million executed instructions. A blocked I/O call
        # still stops producing progress and remains a tooling-only error.
        self.sql_work = 0
        self.sql_phase = 'load'
        def sql_progress():
            self.sql_work += 1000000
            progress('sqlite-vm:' + self.sql_phase, self.sql_work)
            return 0
        self.db.set_progress_handler(sql_progress, 1000000)
        if not reuse:
            self.db.execute('CREATE TABLE events(id INTEGER PRIMARY KEY,tag TEXT,payload TEXT,aid TEXT,stream TEXT,seq INTEGER,target TEXT,node TEXT,kind TEXT)')
        self.lines = metadata['lines'] if reuse else []
        metadata_bytes = 0
        self.evidence_scope = metadata['scope'] if reuse else 'all'
        # Alias dictionaries can also grow with retired generations: keep them
        # on disk rather than retaining every producer sid in Python.
        decoder = Decoder()
        if not reuse:
            decoder.streams = DiskAliases(self.db)
        for count, line in enumerate(lines, 1):
            if count % 4096 == 0:
                progress('load', count)
            require(not getattr(line, 'truncated', False), 'FAIL_OBSERVATION: truncated authoritative evidence')
            # JSON manifests contain numeric arrays such as build_nodes:[0].
            # They are payload, not a later event tag overriding the manifest.
            markers = re.findall(r'\[([A-Z][A-Z0-9_-]*)\]', line)
            if markers:
                e = decoder.expand(line, fields(line))
                if 'tc' in e:
                    require(number(e, 'tc') == tc, 'mixed testcase identities in trace')
                tag = markers[-1]
                require('_checker_chunk' not in e, 'reserved checker field in evidence')
                if tag == 'ORDER-FENCE' and e.get('phase') in ('SNAPSHOT', 'SNAPSHOT-ACCESS') and 'chunks' in e:
                    # The same local checks as Snapshots.consume, performed
                    # while reading as well: corrupt closed evidence must not
                    # require indexing gigabytes before a determinate rejection.
                    count, index, total = number(e, 'chunks'), number(e, 'chunkIndex'), number(e, 'totalEntries')
                    require(count >= 1 and 0 <= index < count and total >= 0 and
                            (e['phase'] == 'SNAPSHOT') == (index == 0),
                            'invalid fence snapshot chunk index/count')
                    values = [] if e['accesses'] == 'none' else e['accesses'].split(',')
                    if not (len(values) <= 256 and len(values) == number(e, 'accessCount')):
                        if os.environ.get('EP_CHECKER_REJECT'):
                            pathlib.Path(os.environ['EP_CHECKER_REJECT']).write_text(json.dumps(dict(
                                assertion='invalid fence snapshot chunk membership count',
                                identity={n: e.get(n) for n in FENCE_ID}, phase=e['phase'],
                                chunks=count, chunkIndex=index, totalEntries=total,
                                accessCount=e['accessCount'], actualEntries=len(values),
                                line_bytes=len(line), line_sha256=hashlib.sha256(line.encode()).hexdigest()), indent=2))
                        raise ValueError('invalid fence snapshot chunk membership count')
                if tag == 'ORDER-EVIDENCE':
                    require(e.get('version') == '2' and e.get('scope') == 'measured',
                            'unknown evidence schema/scope')
                    self.evidence_scope = e['scope']
                if tag == 'ORDER-FENCE' and 'accesses' in e:
                    # Lossless bulk spill: keep large cumulative membership out
                    # of the SQL B-tree/external sorter. It is read back only
                    # when that one fence is reassembled and strictly checked.
                    data = e.pop('accesses').encode('utf-8')
                    e['_checker_chunk'] = (self.chunks.tell(), len(data))
                    self.chunks.write(data)
                aid = json.dumps(key(e, *ACCESS_ID)) if tag in ('ORDER-ACCESS', 'ORDER-OBLIGATION') else None
                stream = json.dumps(key(e, *STREAM)) if aid else None
                self.db.execute('INSERT INTO events(tag,payload,aid,stream,seq,target,node,kind) VALUES(?,?,?,?,?,?,?,?)',
                    (tag, json.dumps(e), aid, stream, int(e.get('orderSeq', '0')), e.get('targetNode'), e.get('node'), e.get('kind')))
                if tag in ('UBCC-STATE', 'HOME-STATE', 'CPU-STATE', 'EP-STATE', 'NODE-STATE',
                           'PROCESS-MANIFEST-INSTANTIATED', 'PROCESS-MANIFEST-FINAL'):
                    # Periodic states are not needed by the exit checker.
                    if tag.startswith('PROCESS-') or e.get('final') == '1':
                        self.lines.append(line)
                        metadata_bytes += len(line)
                        if metadata_bytes > 16 * 2**20:
                            raise ToolingError('endpoint metadata exceeds 16 MiB; inconclusive')
        for name, columns in (
                ('event_tag', 'tag,id'), ('event_access', 'tag,aid'),
                ('event_cut', 'tag,stream,seq'),
                ('event_fence', "tag,json_extract(payload,'$.fenceId'),json_extract(payload,'$.session'),json_extract(payload,'$.node'),json_extract(payload,'$.cpu'),json_extract(payload,'$.contextGeneration')")):
            if not reuse:
                self.sql_phase = 'index:' + name
                self.db.execute('CREATE INDEX ' + name + ' ON events(' + columns + ')')
        self.sql_phase = 'strict-check'
        self.chunks.flush()
        self.db.commit()
        if not reuse:
            (store / 'closed-spool.json').write_text(json.dumps(dict(tc=tc, scope=self.evidence_scope, lines=self.lines)))
        for event in self.get('ORDER-INJECT'):
            completed_expiry = (event.get('phase') == 'EXPIRED' and
                event.get('afterReturn') == '1' and
                event.get('reason') == 'armed-not-triggered')
            require(completed_expiry or event.get('phase') not in ('REJECTED', 'EXPIRED'),
                    'FAIL_INJECTION_NOT_ARMED: perturbation not armed round=' + event.get('round', '?'))
        launches = bounded_group(self.get('ORDER-LAUNCH')) + bounded_group(e for e in self.get('ORDER-MANIFEST') if 'tc' in e)
        if manifest is not None:
            self.config = {k: str(v) for k, v in manifest.items()}
            for launch in launches:
                require(all(self.config.get(k) == v for k, v in launch.items() if k in self.config),
                        'launch differs from supplied manifest')
        elif launches:
            require(len(launches) == 1, 'missing/duplicate run manifest')
            self.config = launches[0]
        else:
            meta = self.get('ORDER-META')
            require(bool(meta), 'missing explicit run configuration')
            self.config = dict(meta[0])
        c = self.config
        require(number(c, 'tc') == tc, 'manifest testcase mismatch')
        self.rounds = number(c, 'rounds')
        self.nodes, self.sockets = number(c, 'nodes'), number(c, 'sockets')
        require(0 < self.rounds <= 1000000 and (self.nodes, self.sockets) in ((2, 1), (2, 2), (8, 1)),
                'invalid rounds/topology')
        require(c['domain'] in ('split-ISH', 'wide-ISH'), 'missing/invalid domain mapping')
        allowed_variants = {254: ('llsc-pair', 'context', 'migration', 'drain', 'pending-ll'),
                            260: tuple(TABLE['variants'][2:]), 261: ('store-order',),
                            262: ('queue-capacity', 'data-reorder', 'ack-loss'),
                            263: ('release-relay', 'acquire-rmw-relay'), 264: ('split-ISH', 'wide-ISH')}
        require(c['variant'] in allowed_variants.get(tc, TABLE['variants']), 'unknown testcase variant')
        require(tc != 264 or c['variant'] == c['domain'], 'scope variant/domain mismatch')
        for env, field in [('EP_ORDER_TC', 'tc'), ('EP_ORDER_VARIANT', 'variant'),
                           ('EP_ORDER_DOMAIN', 'domain'), ('EP_ORDER_ROUNDS', 'rounds'), ('EP_ORDER_SEED', 'seed')]:
            require(env not in os.environ or os.environ[env] == c[field], 'verifier/manifest mismatch ' + field)
        self.roles = self.get('ORDER-ROLE')
        role_count = number(c, 'roles')
        require(role_count > 0, 'empty role configuration')
        role_index = indexed(self.roles, ('role',), 'role')
        require(set(role_index) == {(str(i),) for i in range(role_count)}, 'missing/extra execution role')
        self.pe = lambda e: (number(e, 'node'), number(e, 'thread') if 'thread' in e else number(e, 'cpu'))
        self.role_pes = {self.pe(e) for e in self.roles}
        require(len(self.role_pes) == role_count, 'roles share one execution thread')
        for e in self.roles:
            require(0 <= number(e, 'node') < self.nodes and 0 <= number(e, 'socket') < self.sockets,
                    'role outside topology')
            require(e.get('cpu_model') == 'o3', 'measurement role is not O3')
            require(number(e, 'cpu') == self.pe(e)[1] and
                    number(e, 'socket') == (number(e, 'cpu') // 2 if self.sockets == 2 else 0),
                    'role CPU/socket physical mapping mismatch')
        if 'role_map' in c:
            observed = {':'.join((e['role'], e['node'], e['socket'], e.get('thread', e['cpu']))) for e in self.roles}
            require(observed == csv(c['role_map']), 'execution roles differ from frozen manifest mapping')
        if tc == 259 and self.sockets == 2:
            require(len({key(e, 'node', 'socket') for e in self.roles}) == 4, 'IRIW requires four physical sockets')
        if tc == 259 and self.nodes == 8:
            require(len({e['node'] for e in self.roles}) == 4, '8n IRIW requires four different nodes')
        meta = indexed(self.get('ORDER-META'), ('node', 'thread'), 'role metadata')
        require({tuple(map(int, k)) for k in meta} == self.role_pes, 'missing role metadata')
        for e in meta.values():
            require(all(e.get(k) == c[k] for k in ('tc', 'variant', 'domain', 'rounds', 'seed', 'roles', 'nodes', 'sockets')),
                    'role configuration mismatch')
        # Validate endpoint cardinality against the declared topology, never a
        # list reduced after discovering missing snapshots. This SE config
        # instantiates four CPUs/node, including idle CPUs which must exit.
        expected_cpus = {'%d:%d' % (n, cpu) for n in range(self.nodes) for cpu in range(4)}
        if 'expected_cpus' in c:
            require(csv(c['expected_cpus']) == expected_cpus, 'manifest omits configured CPU endpoints')
        else:
            c['expected_cpus'] = ','.join(sorted(expected_cpus))
        home_pairs = {'%d:%d' % (n, s) for n in range(self.nodes) for s in range(self.sockets)}
        home_flat = {str(n * self.sockets + s) for n in range(self.nodes) for s in range(self.sockets)}
        if 'expected_homes' in c:
            require(csv(c['expected_homes']) in (home_pairs, home_flat), 'manifest omits configured Home endpoints')
        else:
            c['expected_homes'] = ','.join(sorted(home_pairs))

    def get(self, tag):
        return Records(self.db, tag, self.chunks)

    def stages(self):
        if self.tc == 260:
            return ('publication', 'invalidate', 'clear', 'install')
        if self.tc == 262:
            return ('capacity-1', 'capacity-2', 'capacity-default')
        if self.tc == 263:
            return ('release',) if self.config['variant'] == 'release-relay' else ('lse', 'llsc')
        if self.tc == 264:
            return ('ish', 'osh', 'sy')
        return ('main',)

    def results(self):
        results = indexed(self.get('ORDER-RESULT'), ('node', 'thread'), 'terminal result')
        require({tuple(map(int, k)) for k in results} == self.role_pes, 'missing/extra role terminal result')
        expected = self.rounds * len(self.stages())
        for e in results.values():
            require(number(e, 'completed') == expected and number(e, 'errors') == 0 and
                    number(e, 'forbidden') == 0, 'incomplete/error/forbidden terminal result')
        done = [e for e in self.get('PHASE') if e.get('phase') == 'done' and e.get('status') == 'done']
        require({number(e, 'node') for e in done} == set(range(self.nodes)), 'missing configured node exit')
        if self.tc not in (256, 257, 258, 259):
            for stage in self.stages():
                count = 0
                for payload, in self.db.execute("""SELECT payload FROM events WHERE tag='ORDER_ROUND_DONE'
                        AND coalesce(json_extract(payload,'$.stage'),'main')=?
                        ORDER BY CAST(json_extract(payload,'$.round') AS INTEGER)""", (stage,)):
                    e = json.loads(payload)
                    require(number(e, 'round') == count, 'missing/extra ' + stage + ' completed round')
                    require(number(e, 'errors') == 0, 'round errors')
                    count += 1
                require(count == self.rounds, 'missing/extra ' + stage + ' completed round')


def check_litmus(t):
    c, tc = t.config, t.tc
    program = TABLE['programs'][str(tc)]
    require(number(c, 'roles') == program['roles'], 'wrong litmus role count')
    role_nodes = [number(e, 'node') for e in t.roles]
    events = t.get('LITMUS-RESULT')
    complete_rounds(events, t.rounds, 'iteration', 'litmus iteration')
    progress = t.get('LITMUS_ITERATION_DONE')
    complete_rounds(progress, t.rounds, 'iteration', 'litmus iteration completion')
    require(all(number(e, 'errors') == 0 for e in progress), 'litmus iteration error')
    for e in events:
        outcome = tuple(number(e, name) for name in 'abcd'[:program['width']])
        home = (number(e, 'iteration') + number(c, 'seed')) % t.nodes
        allowed = allowed_outcomes(tc, c['variant'], c['domain'], role_nodes, (home, (home + 1) % t.nodes))
        require(outcome in allowed, 'forbidden/out-of-range outcome ' + str(outcome))
    addresses = t.get('ORDER-ADDRESS')
    complete_rounds(addresses, t.rounds, 'iteration', 'address/home rotation metadata')
    require(all(e['x_home'] != e['y_home'] for e in addresses), 'litmus positions must use different Homes')
    require(all(number(e, 'x_home') == (number(e, 'iteration') + number(c, 'seed')) % t.nodes and
                number(e, 'y_home') == (number(e, 'x_home') + 1) % t.nodes and
                number(e, 'socket') == number(e, 'iteration') % t.sockets for e in addresses),
            'Home rotation differs from frozen seed')


def phase_map(events, required):
    result = collections.defaultdict(list)
    for e in events:
        result[e['phase']].append(e)
    for name in required:
        require(len(result[name]) == 1, 'missing/duplicate causal phase ' + name)
    return {name: entries[0] for name, entries in result.items() if len(entries) == 1}


def check_monitor(t):
    variant = t.config['variant']
    if variant == 'llsc-pair':
        check_o3_pairs(t)
        return
    require(variant in ('context', 'migration', 'drain', 'pending-ll'), 'unknown monitor scenario')
    mode = t.config.get('monitor', t.config.get('llsc_mode'))
    require(mode in ('legacy', 'token'), 'missing monitor mode contract')
    guest = t.get('ORDER-MONITOR')
    complete_rounds(guest, t.rounds, label='monitor result')
    for e in guest:
        require(number(e, 'status') != 0 and number(e, 'fresh_status') == 0 and
                number(e, 'value') == number(e, 'old') == number(e, 'round') and
                number(e, 'fresh_value') == number(e, 'round') + 1 and number(e, 'errors') == 0,
                'old SC wrote/succeeded or fresh pair failed')
    rounds = collections.defaultdict(list)
    for e in t.get('MONITOR-LIFECYCLE'):
        rounds[number(e, 'round')].append(e)
    require(set(rounds) == set(range(t.rounds)), 'missing/extra monitor causal round')
    for r in range(t.rounds):
        transaction = rounds[r]
        if variant == 'pending-ll':
            # A speculative/pre-arm LL may return before the control syscall
            # retires. It is not the delayed transaction. Account for it
            # explicitly, then bind the lifecycle to the unique pending LL K.
            pending = [e for e in transaction if e['phase'] == 'LL_PENDING']
            require(len(pending) == 1, 'missing/duplicate pending LL acceptance')
            pending = pending[0]
            identity = ('session', 'node', 'socket', 'cpu', 'context', 'contextGeneration', 'llK', 'line')
            unrelated = [e for e in transaction if e['phase'] in ('LL_ISSUE', 'LL_RETURN') and
                         key(e, *identity) != key(pending, *identity)]
            prior = collections.defaultdict(list)
            for e in unrelated:
                prior[key(e, *identity)].append(e)
            for history in prior.values():
                q = phase_map(history, ('LL_ISSUE', 'LL_RETURN'))
                require(position(q['LL_ISSUE']) < position(q['LL_RETURN']) < position(pending) and
                        number(q['LL_RETURN'], 'installed') == 1,
                        'unaccounted LL before pending lifecycle transaction')
            transaction = [e for e in transaction if e not in unrelated]
        required = ['LL_ISSUE', 'CONTEXT_CLEAR', 'OLD_SC_RETURN', 'FRESH_LL_RETURN', 'FRESH_SC_RETURN']
        required += ['LATE_LL_RETURN'] if variant == 'pending-ll' else ['LL_RETURN']
        if variant == 'pending-ll':
            required += ['LL_PENDING']
        if mode == 'token':
            required += ['RELEASE_SEND', 'RELEASE_ACK']
        control = 'CONTEXT_SWITCH' if variant in ('context', 'pending-ll') else 'DRAIN_BEGIN'
        required += [control]
        if variant in ('drain', 'migration'):
            required += ['DRAIN_END', 'RESUME']
        if variant == 'migration':
            required += ['MIGRATION']
        if variant == 'context':
            required += ['B_LL_RETURN', 'B_SC_RETURN']
        p = phase_map(transaction, required)
        issue, clear, old, fresh, sc = [p[n] for n in ('LL_ISSUE', 'CONTEXT_CLEAR', 'OLD_SC_RETURN', 'FRESH_LL_RETURN', 'FRESH_SC_RETURN')]
        identity = ('session', 'node', 'socket', 'cpu', 'context', 'contextGeneration', 'llK', 'line')
        require(key(issue, *identity) == key(old, *identity), 'old SC does not match original LL identity')
        require(key(issue, *identity) == key(clear, *identity), 'context clear does not match original LL identity')
        require(position(issue) < position(clear) < position(old) < position(fresh) < position(sc),
                'monitor lifecycle causal order')
        if variant in ('context', 'pending-ll'):
            require(position(issue) < position(p[control]) <= position(clear) and
                    p[control]['origin'] == 'threadcontext', 'control is not a real lifecycle entry')
        else:
            # m5.drain is entered only after the controller really suspends A.
            # A drain-specific suspend may emit DRAIN_BEGIN before CLEAR; a
            # separate actual drain entry may emit it afterwards. Neither
            # ordering authorizes migration until drain completion is proved.
            begin, end, resume = p['DRAIN_BEGIN'], p['DRAIN_END'], p['RESUME']
            require(begin['origin'] == 'drain' and position(issue) < position(begin) < position(end) and
                    position(clear) < position(end), 'invalid real drain boundary order')
            require(key(begin, *identity) == key(issue, *identity) == key(end, *identity),
                    'drain boundaries lost original LL identity')
            require(number(end, 'pending_release') == 0, 'drain completed with pending reservation release')
            require(key(resume, 'session', 'node', 'context') == key(issue, 'session', 'node', 'context'),
                    'resume belongs to another execution context')
            if variant == 'migration':
                require(position(end) < position(p['MIGRATION']) < position(resume) < position(old),
                        'migration must follow context clear and completed drain before resume/old SC')
                require(p['MIGRATION']['origin'] == 'takeover', 'migration is not a real takeover')
            else:
                require(position(end) < position(resume) < position(old), 'legacy drain/resume lifecycle order')
        require(number(clear, 'nextGeneration') > number(issue, 'contextGeneration') and
                number(fresh, 'contextGeneration') >= number(clear, 'nextGeneration'), 'context generation did not advance')
        require(number(old, 'success') == 0 and number(old, 'didWrite') == 0 and
                old['old'] == old['new'], 'cancelled old SC wrote')
        require(key(fresh, *identity, 'token', 'epoch') == key(sc, *identity, 'token', 'epoch') and
                number(sc, 'success') == 1 and number(sc, 'didWrite') == 1, 'fresh reservation failed/mismatched')
        require(key(fresh, 'session', 'node', 'context', 'line') == key(issue, 'session', 'node', 'context', 'line') and
                fresh['llK'] != issue['llK'], 'fresh pair does not belong to restored context/line or reused old LL K')
        require(number(fresh, 'old') == number(sc, 'old') == r and number(sc, 'new') == r + 1,
                'fresh pair did not commit the next per-round value')
        if mode == 'token':
            release, ack = p['RELEASE_SEND'], p['RELEASE_ACK']
            require(key(release, *identity, 'token', 'epoch') == key(ack, *identity, 'token', 'epoch'),
                    'cancel ACK identity mismatch')
            require(key(release, *identity) == key(issue, *identity) and
                    position(clear) <= position(release) < position(ack), 'release not causally linked to clear/LL')
            token_source = p['LATE_LL_RETURN'] if variant == 'pending-ll' else p['LL_RETURN']
            require(key(token_source, *identity, 'token', 'epoch') == key(release, *identity, 'token', 'epoch'),
                    'release ACK is not for the old LL token/epoch')
            require(release['reason'] == variant and number(ack, 'pending_release') == 0, 'release lifecycle incomplete')
            for replay in rounds[r]:
                if replay['phase'] in ('RELEASE_REPLAY', 'ACK_REPLAY'):
                    require(key(replay, *identity, 'token', 'epoch') == key(ack, *identity, 'token', 'epoch') and
                            number(replay, 'pending_release') == 0 and number(replay, 'installed') == 0,
                            'duplicate release/ACK changed monitor identity or revived obligation')
            if variant in ('drain', 'migration'):
                require(position(ack) < position(p['DRAIN_END']),
                         'drain/resume ran before release ACK')
        if variant == 'pending-ll':
            late = p['LATE_LL_RETURN']
            require(key(p['LL_PENDING'], *identity) == key(issue, *identity) and
                    position(issue) < position(p['LL_PENDING']) <= position(p[control]) and
                    number(p['LL_PENDING'], 'installed') == 0,
                    'pending LL is not the accepted uninstalled lifecycle transaction')
            require(position(clear) < position(late) < position(old) and number(late, 'installed') == 0 and
                    key(late, *identity) == key(issue, *identity), 'late LL revived cleared generation')
        else:
            require(position(issue) < position(p['LL_RETURN']) < min(position(clear), position(p[control])) and
                    key(p['LL_RETURN'], *identity) == key(issue, *identity), 'control did not follow a real LL return')
        if variant == 'context':
            b, bs = p['B_LL_RETURN'], p['B_SC_RETURN']
            require(key(b, 'cpu', 'context', 'contextGeneration', 'llK', 'token', 'epoch') ==
                    key(bs, 'cpu', 'context', 'contextGeneration', 'llK', 'token', 'epoch') and
                    number(bs, 'success') == 1 and b['line'] != issue['line'] and
                    position(p[control]) < position(b) < position(bs), 'A cancellation corrupted independent B reservation')
        if variant == 'migration':
            migration = p['MIGRATION']
            require(key(migration, *identity, 'token', 'epoch') == key(p['LL_RETURN'], *identity, 'token', 'epoch'),
                    'migration lost original LL/token identity')
            require(migration['old_cpu'] == issue['cpu'] and migration['old_socket'] == issue['socket'] and
                    migration['old_cpu'] != migration['new_cpu'] and migration['new_cpu'] == fresh['cpu'],
                    'no actual CPU takeover')
            require(migration['new_socket'] == fresh['socket'] and
                    key(old, 'executionCpu', 'executionSocket') == key(migration, 'new_cpu', 'new_socket') and
                    key(p['RESUME'], 'cpu', 'socket') == key(migration, 'new_cpu', 'new_socket'),
                    'old SC/fresh pair did not execute at actual migration destination')
            if t.sockets == 2:
                require(p['MIGRATION']['old_socket'] == '0' and p['MIGRATION']['new_socket'] == '1',
                         'missing physical socket0-to-socket1 migration')


def check_o3_pairs(t):
    """Direct O3 pair coverage, explicitly not a lifecycle coverage claim."""
    guest = t.get('ORDER-MONITOR')
    complete_rounds(guest, t.rounds, label='O3 pair result')
    for e in guest:
        r = number(e, 'round')
        require(all(number(e, k) == 0 for k in ('status', 'fresh_status', 'errors')) and
                all(number(e, k) == r for k in ('old', 'value', 'fresh_old')) and
                number(e, 'fresh_value') == r + 1, 'O3 LL/SC pair value/status mismatch')
    causes = [e for e in t.get('LLSC-CAUSE') if e.get('node') == '0' and
              e.get('context') == '0' and number(e, 'line') & 0x7ffffff == 0x40000]
    pairs = collections.defaultdict(list)
    for e in causes:
        if e.get('event') in ('ll_return', 'sc_return', 'sc_local_reject'):
            pairs[key(e, 'node', 'seq_cpu', 'context', 'generation', 'line', 'pair_id')].append(e)
    # O3 can observe additional LL returns without an SC (including a squashed
    # read). They are not committed pairs. Count actual SC endpoints exactly,
    # then require each to have its own earlier LL with identical identity.
    committed = [h for h in pairs.values() if any(e['event'] != 'll_return' for e in h)]
    require(len(committed) == 2 * t.rounds + 1, 'missing/extra real cold/measured LL/SC pairs')
    ordered = sorted(committed, key=lambda h: min(number(e, 'event_seq') for e in h))
    cold = t.get('ORDER-COLD')
    require(len(cold) == 1, 'missing cold pair status')
    for index, history in enumerate(ordered):
        ll = [e for e in history if e['event'] == 'll_return']
        sc = [e for e in history if e['event'] != 'll_return']
        require(len(ll) == len(sc) == 1 and number(ll[0], 'event_seq') < number(sc[0], 'event_seq'),
                'missing/duplicate/reversed real LL/SC endpoint')
        expected = 1 - number(cold[0], 'status') if index == 0 else 1
        require(number(sc[0], 'success') == expected, 'uncontended O3 SC did not commit')
    b = t.get('ORDER-MONITOR-B')
    complete_rounds(b, t.rounds, label='independent O3 pair')
    require(all(number(e, 'status') == number(e, 'errors') == 0 and
                number(e, 'old') == number(e, 'round') and
                number(e, 'value') == number(e, 'round') + 1 for e in b), 'independent O3 pair failed')


def check_single_model(t):
    """Validate actual instantiated endpoints, not just the launch's O3 label."""
    for name in ('setup_cpu', 'measurement_cpu', 'final_cpu', 'setup_cpu_model',
                 'measurement_cpu_model', 'final_cpu_model'):
        require(t.config.get(name) == 'o3', 'single-model manifest mismatch: ' + name)
    require(number(t.config, 'switches_expected') == 0, 'model switches are forbidden')
    for marker in ('PROCESS-MANIFEST-INSTANTIATED', 'PROCESS-MANIFEST-FINAL'):
        manifests = []
        for line in t.lines:
            prefix = '[' + marker + '] '
            if prefix in line:
                manifests.append(json.loads(line.split(prefix, 1)[1]))
        require(len(manifests) == t.nodes and {e['node'] for e in manifests} == set(range(t.nodes)),
                'missing/duplicate actual CPU endpoint manifests')
        for e in manifests:
            require(e['tc'] == t.tc and e['cpu_model'] == 'o3' and not e['hybrid_enabled'] and
                    e['actual_cpu_models'] == ['ArmO3CPU'] * 4 and
                    e['actual_cpu_types'] == ['BaseO3CPU'] * 4 and
                    all(e.get(n) == 'o3' for n in ('setup_cpu', 'measurement_cpu',
                                                  'setup_cpu_model', 'measurement_cpu_model')) and
                    e['switches_expected'] == e['switches_observed'] == 0,
                    'actual endpoint changed CPU model or performed takeover')
            if marker.endswith('FINAL'):
                require(e.get('final_cpu') == e.get('final_cpu_model') == 'o3' and
                        e.get('order_controls_complete') is True, 'incomplete single-model lifecycle')
    require(not t.get('E2E-CPU-SWITCH') and
            not any('takeover' in e or 'from' in e or 'to' in e for e in t.get('ORDER-CPU-PRECHECK')),
            'runtime model switch/fabricated takeover precheck')
    if t.tc == 264:
        prechecks = indexed(t.get('ORDER-CPU-PRECHECK'), ('node', 'cpu'), 'O3 wiring precheck')
        threads = number(t.config, 'threads')
        cpus = [0, 2] if t.sockets == 2 and threads == 2 else list(range(threads))
        require(set(prechecks) == {(str(n), str(c)) for n in range(t.nodes) for c in cpus} and
                all(e.get('cpu_model') == 'o3' and e.get('instructions') == '6' and
                    e.get('marker') == '2' and e.get('switches') == e.get('errors') == '0'
                    for e in prechecks.values()), 'missing/invalid same-O3 six-instruction precheck')
    elif t.config.get('variant') == 'llsc-pair':
        cold = t.get('ORDER-COLD')
        require(len(cold) == 1 and cold[0].get('phase') == 'cold' and
                cold[0].get('cpu_model') == 'o3' and number(cold[0], 'round') == t.rounds and
                number(cold[0], 'status') in (0, 1), 'missing/invalid independent cold LL/SC preparation')
        require(not t.get('ORDER-CONTROL'), 'retired lifecycle control was executed')
    else:
        controls = t.get('ORDER-CONTROL')
        starts = [e for e in controls if e.get('event') in ('drain-begin', 'migration-begin', 'migration-return-begin')]
        require(any(e.get('phase') == 'cold' and number(e, 'round') == t.rounds for e in starts),
                'cold preparation lacks real drain closure')
        for start in starts:
            following = [e for e in controls if e['node'] == start['node'] and
                         e['round'] == start['round'] and position(e) > position(start)]
            end = next((e for e in following if e['event'] == start['event'].replace('-begin', '-end')), None)
            require(end is not None, 'unclosed lifecycle control')
            window = [e for e in following if position(e) < position(end)]
            phases = {name: [e for e in window if e['event'] == name]
                      for name in ('drain-closed', 'resume', 'activate')}
            require(all(len(e) == 1 for e in phases.values()) and
                    position(phases['drain-closed'][0]) < position(phases['resume'][0]) < position(phases['activate'][0]),
                    'lifecycle must close drain, explicitly resume, then activate exactly once')


STREAM = ('session', 'node', 'cpu', 'contextGeneration')
FENCE_ID = STREAM + ('fenceId',)
ACCESS_ID = STREAM + ('orderSeq',)


def check_fence_history(t, scope=False):
    seen = collections.Counter()
    prechecks = collections.defaultdict(list)
    status = dict(histories=0, tagged=False, positional_error=None)
    for window in fence_windows(t):
        graph = DependencyGraph()
        check_fence_window(window, scope, graph, seen, prechecks, status)
        # All non-time edges are confined to this producer generation (cut
        # membership explicitly checks a[:-1] == fid[:-1]). Global time edges
        # only move forward. A global cycle therefore contains a non-forward
        # timed dependency path in one stream, also a cycle with that stream's
        # own timestamp buckets. Conversely every local cycle is global.
        # Checking/releasing each graph is thus equivalent, not a weaker DAG.
        graph.ordered()
        graph.check()
        del graph
    require(status['histories'] > 0, 'missing actual fence cut histories')
    if scope and status['tagged']:
        threads = int(t.config['threads'])
        cpus = [0, 2] if t.sockets == 2 and threads == 2 else list(range(threads))
        expected = collections.Counter(k + '-' + d for k in ('dmb', 'dsb') for d in ('ish', 'osh', 'sy'))
        require(set(prechecks) == {(str(n), str(c)) for n in range(t.nodes) for c in cpus} and
                all(collections.Counter(v) == expected for v in prechecks.values()),
                'missing/duplicate actual six-instruction precheck histories')
    require(len(seen) == t.rounds * len(t.stages()) and all(
        0 <= r < t.rounds and s in t.stages() and n == 1 for (r, s), n in seen.items()),
        'missing/duplicate actual per-stage fence')
    # Preserve cycle-first diagnostics without a second SQL/pass over evidence.
    require(status['positional_error'] is None, status['positional_error'])


def check_fence_window(t, scope, graph, seen, prechecks, status):
    accesses = (StreamAccesses(t.get('ORDER-ACCESS'), t.stream) if hasattr(t, 'stream') else
                indexed(t.get('ORDER-ACCESS'), ACCESS_ID, 'architectural access'))
    obligations = t.get('ORDER-OBLIGATION')
    access_children = (StreamChildren(obligations, t.stream) if hasattr(t, 'stream') else
                       collections.defaultdict(list))
    for e in (() if hasattr(t, 'stream') else obligations):
        access_children[key(e, *ACCESS_ID)].append(e)
    histories = collections.defaultdict(list)
    for e in (t.begins if hasattr(t, 'begins') else t.get('ORDER-FENCE')):
        if 'phase' in e and 'fenceId' in e:
            histories[key(e, *FENCE_ID)].append(e)
    # Count all histories below, including a malformed identity with no BEGIN.
    prefix_counts = fence_prefix_counts(t, histories, accesses)
    scope_snapshots = collections.defaultdict(list)
    if scope:
        for e in t.get('ORDER-SCOPE'):
            if e.get('phase') == 'SNAPSHOT':
                scope_snapshots[key(e, *FENCE_ID)].append(e)
    status['tagged'] |= any(bool(e.get('measurement')) for events in histories.values() for e in events)
    access_graph, child_graph = {}, {}
    # All cut vertices are sources (no incoming edges). Quotienting these
    # sources preserves cycles exactly and stores each cut->access edge once,
    # rather than once per occurrence in cumulative snapshot serializations.
    cut_vertex = graph.vertex('fence.cuts:source')
    for aid, a in accesses.items():
        v = graph.vertex('access:' + ':'.join(aid))
        access_graph[aid] = v
        graph.edge(cut_vertex, v, 'fence.cut -> access')
    for count, e in enumerate(obligations, 1):
        identity = json.dumps(key(e, *ACCESS_ID, 'childId', 'kind'))
        if e['phase'] not in ('REGISTER', 'COMPLETE', 'CANCEL'):
            continue
        v = graph.vertex('child:' + identity + ':' + e['phase'], position(e))
        endpoints = child_graph.setdefault(identity, [None, None])
        column = 0 if e['phase'] == 'REGISTER' else 1
        # Duplicate endpoints are still rejected by the original strict checks.
        endpoints[column] = v
        av = access_graph.get(key(e, *ACCESS_ID))
        if av is not None and e['phase'] == 'REGISTER':
            graph.edge(av, v, 'access -> child REGISTER')
        if count % 4096 == 0:
            progress('child-index', count)
    for reg, terminal in child_graph.values():
        if reg is not None and terminal is not None:
            graph.edge(reg, terminal, 'REGISTER -> terminal COMPLETE/CANCEL')
    injections = collections.defaultdict(list)
    for e in t.get('ORDER-INJECT'):
        if e.get('phase') == 'TRIGGER' and all(n in e for n in ACCESS_ID):
            injections[key(e, *ACCESS_ID)].append(e)
    scope_cache = {}
    def scope_access(a):
        # An access's child closure/proof never changes between cumulative
        # fences. Compute once, but only reject errors if selected by a cut.
        if a in scope_cache:
            return scope_cache[a]
        e = accesses[a]
        groups = collections.defaultdict(list)
        for child in access_children[a]:
            groups[key(child, *ACCESS_ID, 'childId', 'kind')].append(child)
        errors, latest, terminals, terminal_ids = [], None, [], set()
        bad_order = False
        for identity, history in groups.items():
            ends = [x for x in history if x['phase'] in ('COMPLETE', 'CANCEL')]
            if len(ends) != 1:
                errors.append('missing/duplicate child terminal')
                continue
            regs = [x for x in history if x['phase'] == 'REGISTER']
            if len(regs) != 1:
                errors.append('missing/duplicate causal phase REGISTER')
                continue
            end = ends[0]
            terminal_ids.add(end['childId'])
            at = position(end)
            vertex = child_graph[json.dumps(identity)][1]
            if latest is None or at > latest:
                latest, terminals = at, [vertex]
            elif at == latest:
                terminals.append(vertex)
            bad_order |= not position(regs[0]) < at
            if not ((end['phase'] == 'CANCEL' and end['proof'] == 'Squash') or
                    (end['phase'] == 'COMPLETE' and end['proof'] in
                     ('ClearAck', 'InvalidateAck', 'InstallAck', 'PublicationAck',
                      'AtomicResultAck', 'LoadComplete', 'StoreVisible'))):
                errors.append('transport send is not completion proof')
        if not groups:
            errors.append('cut missing causal child obligations')
        if not terminal_ids:
            errors.append('cut predecessor has no terminal obligation')
        if csv(e['children']) != terminal_ids:
            errors.append('missing/extra registered cut child')
        result = (e['home'], latest, terminals, bad_order, errors)
        scope_cache[a] = result
        return result
    for fid, events in (t.histories if hasattr(t, 'histories') else histories).items():
        status['histories'] += 1
        progress('fence', int(fid[-1]))
        events = events if hasattr(t, 'histories') else reassemble(events)
        for required in ('BEGIN', 'SNAPSHOT', 'RETURN'):
            require(any(e['phase'] == required for e in events), 'missing ' + required + ' at EOF ' + str(fid))
        p = phase_map(events, ('BEGIN', 'SNAPSHOT', 'RETURN'))
        begin, snap, ret = p['BEGIN'], p['SNAPSHOT'], p['RETURN']
        status['tagged'] |= any(bool(e.get('measurement')) for e in events)
        if not position(begin) <= position(snap) < position(ret):
            status['positional_error'] = status['positional_error'] or 'fence return before snapshot'
        vertices = {name: graph.vertex('fence:' + ':'.join(fid) + ':' + name, position(p[name]))
                    for name in ('BEGIN', 'SNAPSHOT', 'RETURN')}
        graph.edge(vertices['BEGIN'], vertices['SNAPSHOT'], 'BEGIN -> SNAPSHOT')
        graph.edge(vertices['SNAPSHOT'], vertices['RETURN'], 'SNAPSHOT -> RETURN')
        measurement = begin.get('measurement', 'scope' if scope else 'completion')
        measured = measurement not in ('setup', 'precheck')
        if 'measurement' in begin:
            require(all(e.get('measurement') == measurement for e in (snap, ret)),
                    'fence measurement identity changed')
            require(begin.get('initiator') == begin['node'] + ':' + begin['cpu'] and
                    snap.get('initiator') == begin.get('initiator'), 'fence initiator changed')
        if measurement == 'precheck':
            prechecks[(begin['node'], begin['cpu'])].append(begin['kind'] + '-' + begin['domain'])
        require(number(snap, 'clockAligned') == 1, 'fence causal timestamps lack explicit aligned clock proof')
        # DAG is checked before positional failures are returned, so a causal
        # contradiction reports the exact closed dependency cycle.
        require(all(e['cutSeq'] == begin['cutSeq'] for e in events), 'retry/response changed fence cut')
        require(all(e['domain'] == begin['domain'] for e in events), 'retry/response changed fence domain')
        require(all(e['kind'] == begin['kind'] and e['accessClass'] == begin['accessClass'] for e in events),
                'retry/response changed fence kind/access class')
        require(begin['kind'] in ('dmb', 'dsb'), 'unknown fence kind')
        if measurement == 'setup' and getattr(t, 'evidence_scope', 'all') == 'measured':
            # v2 retains setup descriptors/liveness, not setup access histories.
            # Measured fences still prove their entire same-generation prefix;
            # no measured child/ACK/cut assertion below is relaxed.
            continue
        def covered(e):
            domain = begin['domain']
            require(domain in ('ish', 'osh', 'sy'), 'unknown fence domain')
            access_class = begin['accessClass']
            require(access_class in ('all', 'ld', 'st'), 'unknown fence access filter')
            if access_class == 'st' and e['kind'] not in ('store', 'atomic'):
                return False
            if access_class == 'ld' and e['kind'] not in ('load', 'atomic'):
                return False
            return domain != 'ish' or t.config['domain'] == 'wide-ISH' or e['targetNode'] == begin['node']
        described = csv(snap['accesses'])
        selected = {tuple(a.split(':')) for a in described}
        cut = number(begin, 'cutSeq')
        # Count the independent expected prefix once via its preindexed scope/
        # access-class sequence list, then validate each explicit snapshot member.
        # Never rescan all prior access records for each fence (R12). Work below
        # is proportional to the actual serialized cut/child evidence, not rounds
        # multiplied by the complete history; index construction sorts only once.
        expected_count = prefix_counts[fid]
        require(bool(selected) or not measured, 'empty fabricated fence cut')
        require(len(selected) == expected_count and all(a in accesses and a[:-1] == fid[:-1] and
                    number(accesses[a], 'orderSeq') <= cut and covered(accesses[a]) for a in selected),
                'snapshot is not the actual predecessor cut')
        if scope:
            homes, latest, terminals = set(), None, []
            elided = csv(snap.get('elided', '-'))
            for a in selected:
                home, at, vertices_end, bad_order, errors = scope_access(a)
                require(not errors, errors[0] if errors else '')
                homes.add(home)
                if bad_order or at > position(ret):
                    status['positional_error'] = status['positional_error'] or 'fence returned before child ACK/data completion'
                if home in elided:
                    require(at <= position(snap), 'elided Home has no completed predecessor proof at snapshot')
                if latest is None or at > latest:
                    latest, terminals = at, list(vertices_end)
                elif at == latest:
                    terminals.extend(vertices_end)
            graph.edge(cut_vertex, vertices['BEGIN'], 'cut -> BEGIN')
            for terminal in terminals:
                graph.edge(terminal, vertices['RETURN'], 'child terminal -> fence RETURN')
            require(csv(snap['targets']) | elided == homes and not (csv(snap['targets']) & elided),
                    'fence targets omit/expand actual Homes')
            children = ()
        else:
            homes = None
        children = [e for a in selected for e in access_children[a]] if not scope else ()
        graph.edge(cut_vertex, vertices['BEGIN'], 'cut -> BEGIN')
        by_child = collections.defaultdict(list)
        for e in children:
            by_child[key(e, *ACCESS_ID, 'childId', 'kind')].append(e)
        require(scope or bool(by_child) or not selected, 'cut missing causal child obligations')
        endpoints = homes if scope else {accesses[a]['home'] for a in selected}
        require(csv(snap['targets']) | csv(snap.get('elided', '-')) == endpoints and
                not (csv(snap['targets']) & csv(snap.get('elided', '-'))), 'fence targets omit/expand actual Homes')
        latest_terminal, latest_vertices = None, []
        for child, history in by_child.items():
            terminals = [e for e in history if e['phase'] in ('COMPLETE', 'CANCEL')]
            require(len(terminals) == 1, 'missing/duplicate child terminal')
            child_phases = phase_map(history, ('REGISTER',))
            registered, complete = child_phases['REGISTER'], terminals[0]
            terminal = child_graph[json.dumps(child)][1]
            # Every other terminal already reaches the latest timestamp bucket.
            # One edge from its maximum is the exact transitive reduction of
            # all selected terminal -> RETURN edges, not a dropped obligation.
            at = position(complete)
            if latest_terminal is None or at > latest_terminal:
                latest_terminal, latest_vertices = at, [terminal]
            elif at == latest_terminal:
                latest_vertices.append(terminal)
            if not position(registered) < position(complete) <= position(ret):
                status['positional_error'] = status['positional_error'] or 'fence returned before child ACK/data completion'
            require((complete['phase'] == 'CANCEL' and complete['proof'] == 'Squash') or
                    (complete['phase'] == 'COMPLETE' and complete['proof'] in
                     ('ClearAck', 'InvalidateAck', 'InstallAck', 'PublicationAck',
                       'AtomicResultAck', 'LoadComplete', 'StoreVisible')), 'transport send is not completion proof')
        for terminal in latest_vertices:
            graph.edge(terminal, vertices['RETURN'], 'child terminal -> fence RETURN')
        for a in (() if scope else selected):
            matching = [e for e in access_children[a] if e['phase'] in ('COMPLETE', 'CANCEL')]
            require(bool(matching), 'cut predecessor has no terminal obligation')
            require(csv(accesses[a]['children']) == {e['childId'] for e in matching}, 'missing/extra registered cut child')
            if accesses[a]['home'] in csv(snap.get('elided', '-')):
                require(all(position(e) <= position(snap) for e in matching),
                        'elided Home has no completed predecessor proof at snapshot')
        require(number(ret, 'pending') == 0 and number(ret, 'retireCount') == 1, 'fence retired twice/with holes')
        if measured:
            require(number(ret, 'unrelatedProgress') > 0, 'unrelated PE did not progress during fence')
        for e in events:
            if e['phase'] in ('RETRY', 'RESPONSE_REPLAY'):
                require(e.get('retireCount', '1') == '1', 'duplicate fence/response caused extra retirement')
        if measured:
            seen[(number(begin, 'round'), begin['stage'])] += 1
        if not scope and measured:
            require(begin['kind'] + '-' + begin['domain'] == t.config['variant'],
                    'actual fence instruction/domain differs from variant')
            kinds = {accesses[a]['kind'] for a in selected}
            local_ish = begin['domain'] == 'ish' and t.config['domain'] == 'split-ISH'
            required_homes = min(2, t.sockets) if local_ish else 2
            require({'store', 'load', 'atomic'}.issubset(kinds) and len(endpoints) >= required_homes,
                    'fence cut lacks two Homes, load/acquire, store or atomic')
            store_lines = {accesses[a]['line'] for a in selected if accesses[a]['kind'] == 'store'}
            require(len(store_lines) >= 2, 'fence cut lacks two distinct store lines')
            require(any(accesses[a].get('acquire') == '1' for a in selected),
                    'fence cut missing acquire predecessor')
            expected_kind = {'publication': 'publication', 'invalidate': 'invalidate', 'clear': 'clear', 'install': 'install'}[begin['stage']]
            delayed = [e for e in children if e['kind'] == expected_kind and e['phase'] == 'COMPLETE']
            if expected_kind == 'install' and not delayed:
                # UBCC's real requester-install completion is ClearAck.
                delayed = [e for e in children if e['kind'] == 'clear' and e['phase'] == 'COMPLETE']
            def perturbed(e):
                if e.get('injected') == '1' and number(e, 'delayTicks') > 0:
                    return True
                return any(injection.get('phase') == 'TRIGGER' and
                    all(injection.get(n) == e.get(n) for n in ACCESS_ID) and
                    injection.get('round') == begin['round'] and
                    int(injection.get('delayTicks', injection.get('delay', '0'))) > 0
                     for injection in injections[key(e, *ACCESS_ID)])
            require(bool(delayed) and any(perturbed(e) for e in delayed),
                     'target completion delay injection did not actually trigger')
        if begin['kind'] == 'dsb':
            require('REGISTER_RETIRE' in p and position(ret) < position(p['REGISTER_RETIRE']), 'DSB non-memory instruction retired early')
        if scope and measured:
            scopes = scope_snapshots[fid]
            require(len(scopes) == 1, 'missing actual scope snapshot')
            e = scopes[0]
            expected_nodes = {str(i) for i in range(t.nodes)}
            if begin['domain'] == 'ish' and t.config['domain'] == 'split-ISH':
                expected_nodes = {begin['node']}
            require(csv(e['coveredNodes']) == expected_nodes and csv(e['targets']) == csv(snap['targets']),
                    'ISH/OSH/SY domain snapshot mismatch')
            require(number(e, 'unrelatedProgress') > 0 and number(e, 'unrelatedPending') > 0 and
                    number(e, 'collectiveParticipants') == 1 and number(e, 'postCutWaited') == 0,
                     'fence waited on unrelated PE/post-cut or used rendezvous')


def sorted_records(t, tag, names, predicate=lambda e: True):
    """External sort with integer fields (no cross-node in-memory list)."""
    order = ','.join("CAST(json_extract(payload,'$.%s') AS INTEGER)" % n for n in names)
    for payload, in t.db.execute('SELECT payload FROM events WHERE tag=? ORDER BY ' + order, (tag,)):
        e = json.loads(payload)
        if predicate(e):
            yield e


def check_store_disk(t):
    groups = DiskGroups(t, 'ORDER-STORE', ACCESS_ID)
    writer, previous_apply, previous_seq = None, None, -1
    total = 0
    for e in sorted_records(t, 'ORDER-STORE', ('orderSeq',), lambda e: e.get('phase') == 'ARCH'):
        total += 1
        r = number(e, 'round')
        require(0 <= r < t.rounds, 'missing two same-value stores per round')
        identity = key(e, 'node', 'cpu', 'line')
        require(writer is None or writer == identity, 'TC261 is not a single writer/address')
        writer = identity
        h = groups[key(e, *ACCESS_ID)]
        require(len({v['phase'] for v in h}) == len(h), 'duplicate architectural/internal store identity')
        p = {v['phase']: v for v in h}
        require(set(p) == {'ARCH', 'ENQUEUE', 'APPLY'}, 'missing writer/EP/Home store history')
        seq = number(e, 'orderSeq')
        require(seq > previous_seq, 'same-address store order reversed')
        previous_seq = seq
        require(position(p['ARCH']) < position(p['ENQUEUE']) <= position(p['APPLY']), 'store applied before enqueue')
        require(previous_apply is None or previous_apply < position(p['APPLY']), 'Home same-address application reversed')
        previous_apply = position(p['APPLY'])
        require(len({v['value'] for v in h}) == 1, 'store data changed between CPU and Home')
        require(number(e, 'value') == r + 1, 'writer did not store increasing sequence')
    require(total == 2 * t.rounds and len(groups) == total, 'missing actual same-value architecture stores')
    count = 0
    for r, n in t.db.execute("""SELECT CAST(json_extract(payload,'$.round') AS INTEGER),count(*)
            FROM events WHERE tag='ORDER-STORE' AND json_extract(payload,'$.phase')='ARCH'
            GROUP BY 1 ORDER BY 1"""):
        require(r == count and n == 2, 'missing two same-value stores per round')
        count += 1
    require(count == t.rounds, 'missing two same-value stores per round')
    readers = t.role_pes - {(int(writer[0]), int(writer[1]))}
    found, current, count, last = set(), None, 0, -1
    for e in sorted_records(t, 'ORDER-OBSERVE', ('node', 'thread', 'cpu', 'sample')):
        pe = t.pe(e)
        if pe != current:
            if current is not None:
                require(count == t.rounds, 'missing reader observation samples')
            current, count, last = pe, 0, -1
            found.add(pe)
        value = number(e, 'value')
        require(number(e, 'sample') == count, 'missing reader observation samples')
        require(last <= value <= t.rounds and value >= 0, 'reader observed a same-address reversal')
        count, last = count + 1, value
    require(found == readers and bool(readers) and count == t.rounds, 'missing remote observation history')
    finals = bounded_group(t.get('ORDER-STORE-FINAL'))
    require({t.pe(e) for e in finals} == readers and len(finals) == len(readers), 'missing final reader drain')
    require(all(number(e, 'value') == t.rounds and number(e, 'guard') == 0x5a5aa5a5 and
        number(e, 'expectedGuard') == 0x5a5aa5a5 and e['drained'] == '1' and e.get('errors') == '0' for e in finals),
        'final store/neighbor guard/drain mismatch')
    require(any(all(number(e, k) > 0 for k in ('sameValue', 'dirtyOwnerTransfer', 'neighborGuard'))
        for e in t.get('ORDER-STORE-COVERAGE')), 'missing same-value/dirty-owner/guard store coverage')


def check_queue_disk(t):
    db = t.db
    groups = DiskGroups(t, 'ORDER-QUEUE', ('stage', 'session', 'node', 'socket', 'commitId'),
                        lambda e: 'phase' in e and e['phase'] != 'SUMMARY')
    db.execute('''CREATE TABLE queue_terminal(stage TEXT,line TEXT,phase TEXT,tick INTEGER,eseq INTEGER,
        generation INTEGER,seq INTEGER,identity TEXT,depth INTEGER,round INTEGER,independent INTEGER)''')
    for identity, history in groups.items():
        p = phase_map(history, ('ADMIT', 'DATA', 'APPLY', 'COMPLETE'))
        require(len({key(e, 'line', 'orderSeq', 'commitId') for e in history}) == 1, 'queue retry changed identity/sequence')
        require(position(p['ADMIT']) < position(p['DATA']) <= position(p['APPLY']) < position(p['COMPLETE']),
                'queue completion before data/application')
        for phase in ('ADMIT', 'DATA', 'COMPLETE'):
            e = p[phase]
            db.execute('INSERT INTO queue_terminal VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                (e['stage'], json.dumps(key(e, 'node', 'cpu', 'line')), phase, *position(e),
                 number(e, 'contextGeneration'), number(e, 'orderSeq'), json.dumps(identity),
                 int(e.get('depth', 0)), number(e, 'round'), int(e.get('independent', 0))))
    db.execute('CREATE INDEX queue_order ON queue_terminal(stage,line,phase,tick,eseq)')
    db.execute('CREATE TABLE queue_live(identity TEXT PRIMARY KEY,line TEXT)')
    db.execute('CREATE INDEX queue_live_line ON queue_live(line)')
    db.execute('CREATE TABLE queue_depth(line TEXT PRIMARY KEY,n INTEGER)')
    for stage in t.stages():
        summaries = bounded_group(e for e in t.get('ORDER-QUEUE') if e.get('stage') == stage and e.get('phase') == 'SUMMARY')
        require(len(summaries) == 1, 'missing queue capacity substage summary')
        summary = summaries[0]
        capacity = number(summary, 'capacity')
        if stage != 'capacity-default':
            require(capacity == int(stage.rsplit('-', 1)[1]), 'wrong queue capacity sweep')
        require(capacity > 0 and number(summary, 'maxDepth') == capacity and all(
            number(summary, n) > 0 for n in ('rejected', 'retried', 'independentProgress')),
            'backpressure/depth/independent progress not covered')
        phases, late = set(), False
        for e in t.get('ORDER-QUEUE'):
            if e.get('stage') == stage and 'phase' in e:
                phases.add(e['phase'])
                if e['phase'] == 'LATE_CLEAR':
                    late |= number(e, 'delayTicks') > number(summary, 'oldTombstoneTicks')
        require({'REJECT', 'RETRY'} <= phases, 'missing actual queue rejection/retry identity')
        total, high = 0, 0
        # Exact live set is disk backed, including maliciously wide windows.
        for line, phase, identity, depth in db.execute('''SELECT line,phase,identity,depth FROM queue_terminal
                WHERE stage=? AND phase IN ('ADMIT','COMPLETE') ORDER BY tick,eseq,rowid''', (stage,)):
            if phase == 'ADMIT':
                require(db.execute('SELECT 1 FROM queue_live WHERE identity=?', (identity,)).fetchone() is None, 'queue accepted identity twice')
                db.execute('INSERT INTO queue_live VALUES(?,?)', (identity, line))
                db.execute('INSERT INTO queue_depth VALUES(?,1) ON CONFLICT(line) DO UPDATE SET n=n+1', (line,))
                actual = db.execute('SELECT n FROM queue_depth WHERE line=?', (line,)).fetchone()[0]
                require(0 < depth <= capacity and actual == depth, 'queue logged depth does not match actual live identities')
                high = max(high, depth)
                total += 1
            else:
                require(db.execute('DELETE FROM queue_live WHERE identity=?', (identity,)).rowcount == 1, 'queue completed unaccepted identity')
                db.execute('UPDATE queue_depth SET n=n-1 WHERE line=?', (line,))
        require(total >= 2 * t.rounds, 'missing two stores per queue round')
        require(high == capacity and db.execute('SELECT 1 FROM queue_live LIMIT 1').fetchone() is None,
                'queue did not reach capacity or failed to drain')
        expected_round = 0
        for r, count in db.execute("SELECT round,count(*) FROM queue_terminal WHERE stage=? AND phase='ADMIT' AND independent=0 GROUP BY round ORDER BY round", (stage,)):
            require(r == expected_round and count >= 2, 'missing same-line store pair in capacity substage round')
            expected_round += 1
        require(expected_round == t.rounds, 'missing same-line store pair in capacity substage round')
        reordered = False
        for phase in ('COMPLETE', 'DATA'):
            current, last = None, None
            for line, generation, seq in db.execute('''SELECT line,generation,seq FROM queue_terminal
                    WHERE stage=? AND phase=? ORDER BY line,tick,eseq,rowid''', (stage, phase)):
                pair = (generation, seq)
                if line != current:
                    current, last = line, None
                if last is not None:
                    if phase == 'COMPLETE' or t.config['variant'] == 'queue-capacity':
                        require(last < pair, 'same-line Home apply reversed/duplicated' if phase == 'COMPLETE'
                                else 'same-line cache data application reversed/duplicated')
                    if phase == 'DATA' and last[1] > seq:
                        reordered = True
                last = pair
        if t.config['variant'] == 'data-reorder' and capacity >= 2:
            require(number(summary, 'dataReordered') > 0, 'store data reorder injection missing')
            require(reordered, 'no actual out-of-order store data arrival')
        if t.config['variant'] == 'ack-loss':
            require(number(summary, 'ackLost') > 0 and number(summary, 'ackDuplicated') > 0 and
                number(summary, 'lateClearTicks') > number(summary, 'oldTombstoneTicks'), 'late/lost/duplicate ACK injection missing')
            require({'ACK_DROP', 'ACK_DUPLICATE', 'LATE_CLEAR'} <= phases and late,
                    'missing actual lost/duplicate/late-Clear queue events')


def check_store_history(t):
    if hasattr(t, 'db'):
        return check_store_disk(t)
    stores = [e for e in t.get('ORDER-STORE') if e.get('phase') == 'ARCH']
    require(len(stores) == 2 * t.rounds, 'missing actual same-value architecture stores')
    require(collections.Counter(number(e, 'round') for e in stores) == collections.Counter({r: 2 for r in range(t.rounds)}),
            'missing two same-value stores per round')
    require(len({key(e, 'node', 'cpu', 'line') for e in stores}) == 1, 'TC261 is not a single writer/address')
    histories = collections.defaultdict(dict)
    for e in t.get('ORDER-STORE'):
        k = key(e, *ACCESS_ID)
        require(e['phase'] not in histories[k], 'duplicate architectural/internal store identity')
        histories[k][e['phase']] = e
    last = {p: -1 for p in ('ARCH', 'ENQUEUE', 'APPLY')}
    previous_apply = None
    for e in sorted(stores, key=lambda e: number(e, 'orderSeq')):
        h = histories[key(e, *ACCESS_ID)]
        require(set(h) == set(last), 'missing writer/EP/Home store history')
        for phase in last:
            require(number(h[phase], 'orderSeq') > last[phase], 'same-address store order reversed')
            last[phase] = number(h[phase], 'orderSeq')
        require(position(h['ARCH']) < position(h['ENQUEUE']) <= position(h['APPLY']), 'store applied before enqueue')
        require(previous_apply is None or previous_apply < position(h['APPLY']), 'Home same-address application reversed')
        previous_apply = position(h['APPLY'])
        require(len({v['value'] for v in h.values()}) == 1, 'store data changed between CPU and Home')
        require(number(e, 'value') == number(e, 'round') + 1, 'writer did not store increasing sequence')
    observed = collections.defaultdict(list)
    for e in t.get('ORDER-OBSERVE'):
        observed[t.pe(e)].append(e)
    readers = t.role_pes - {t.pe(stores[0])}
    require(set(observed) == readers and bool(readers), 'missing remote observation history')
    for reader, history in observed.items():
        sample_index = indexed(history, ('sample',), 'reader observation')
        require(len(history) == t.rounds and {int(k[0]) for k in sample_index} == set(range(t.rounds)),
                'missing reader observation samples')
        values = [number(e, 'value') for e in sorted(history, key=lambda e: number(e, 'sample'))]
        require(all(0 <= v <= t.rounds for v in values) and values == sorted(values), 'reader observed a same-address reversal')
    finals = t.get('ORDER-STORE-FINAL')
    require({t.pe(e) for e in finals} == readers and len(finals) == len(readers), 'missing final reader drain')
    require(all(number(e, 'value') == t.rounds and number(e, 'guard') == 0x5a5aa5a5 and
                number(e, 'expectedGuard') == 0x5a5aa5a5 and e['drained'] == '1' and e.get('errors') == '0' for e in finals),
            'final store/neighbor guard/drain mismatch')
    coverage = t.get('ORDER-STORE-COVERAGE')
    require(any(all(number(e, k) > 0 for k in ('sameValue', 'dirtyOwnerTransfer', 'neighborGuard')) for e in coverage),
            'missing same-value/dirty-owner/guard store coverage')


def check_queue(t):
    if hasattr(t, 'db'):
        return check_queue_disk(t)
    events = [e for e in t.get('ORDER-QUEUE') if 'phase' in e]
    for stage in t.stages():
        stage_events = [e for e in events if e['stage'] == stage]
        summaries = [e for e in stage_events if e['phase'] == 'SUMMARY']
        require(len(summaries) == 1, 'missing queue capacity substage summary')
        summary = summaries[0]
        capacity = number(summary, 'capacity')
        if stage != 'capacity-default':
            require(capacity == int(stage.rsplit('-', 1)[1]), 'wrong queue capacity sweep')
        require(capacity > 0 and number(summary, 'maxDepth') == capacity and
                number(summary, 'rejected') > 0 and number(summary, 'retried') > 0 and
                number(summary, 'independentProgress') > 0, 'backpressure/depth/independent progress not covered')
        histories = collections.defaultdict(list)
        for e in stage_events:
            if e['phase'] != 'SUMMARY':
                histories[key(e, 'session', 'node', 'socket', 'commitId')].append(e)
        require(bool(histories), 'queue has no identity histories')
        require(any(e['phase'] == 'REJECT' for e in stage_events) and
                any(e['phase'] == 'RETRY' for e in stage_events), 'missing actual queue rejection/retry identity')
        accepted, applied = [], []
        data_ready = []
        for identity, history in histories.items():
            p = phase_map(history, ('ADMIT', 'DATA', 'APPLY', 'COMPLETE'))
            require(len({key(e, 'line', 'orderSeq', 'commitId') for e in history}) == 1, 'queue retry changed identity/sequence')
            require(position(p['ADMIT']) < position(p['DATA']) <= position(p['APPLY']) < position(p['COMPLETE']),
                    'queue completion before data/application')
            accepted.append(p['ADMIT'])
            applied.append(p['APPLY'])
            data_ready.append(p['DATA'])
        require(len(accepted) >= 2 * t.rounds, 'missing two stores per queue round')
        require(all(0 < number(e, 'depth') <= capacity for e in accepted) and
                max(number(e, 'depth') for e in accepted) == capacity, 'actual queue depth did not reach configured capacity')
        live = collections.defaultdict(set)
        high_water = 0
        lifecycle = [e for history in histories.values() for e in history if e['phase'] in ('ADMIT', 'COMPLETE')]
        for e in sorted(lifecycle, key=position):
            line_key = key(e, 'node', 'cpu', 'line')
            identity = key(e, 'session', 'node', 'socket', 'commitId')
            if e['phase'] == 'ADMIT':
                require(identity not in live[line_key], 'queue accepted identity twice')
                live[line_key].add(identity)
                require(len(live[line_key]) == number(e, 'depth'), 'queue logged depth does not match actual live identities')
                high_water = max(high_water, len(live[line_key]))
            else:
                require(identity in live[line_key], 'queue completed unaccepted identity')
                live[line_key].remove(identity)
        require(high_water == capacity and not any(live.values()), 'queue did not reach capacity or failed to drain')
        rounds = collections.Counter(number(e, 'round') for e in accepted if e.get('independent', '0') == '0')
        require(set(rounds) == set(range(t.rounds)) and all(count >= 2 for count in rounds.values()),
                'missing same-line store pair in capacity substage round')
        lines = collections.defaultdict(list)
        for e in applied:
            lines[key(e, 'node', 'cpu', 'line')].append(e)
        for entries in lines.values():
            # A real syscall boundary advances the architectural generation and
            # restarts its sequence. Compare the full order identity, not seq
            # alone across different retired generations.
            # APPLY is emitted on publication-proof delivery. A deliberately
            # held ACK can arrive after younger proofs, without reversing the
            # cache data application. COMPLETE is the ordered terminal drain;
            # DATA is the actual CPU/cache return, before the ACK hold.
            identities = {key(e, 'session', 'node', 'socket', 'commitId') for e in entries}
            terminal = [e for identity in identities for e in histories[identity]
                        if e['phase'] == 'COMPLETE']
            seqs = [(number(e, 'contextGeneration'), number(e, 'orderSeq'))
                    for e in sorted(terminal, key=position)]
            require(seqs == sorted(seqs) and len(set(seqs)) == len(seqs), 'same-line Home apply reversed/duplicated')
            if t.config['variant'] == 'queue-capacity':
                returned = [e for identity in identities for e in histories[identity] if e['phase'] == 'DATA']
                seqs = [(number(e, 'contextGeneration'), number(e, 'orderSeq'))
                        for e in sorted(returned, key=position)]
                require(seqs == sorted(seqs) and len(set(seqs)) == len(seqs),
                        'same-line cache data application reversed/duplicated')
        # Capacity one deliberately serializes this line and cannot have two
        # admitted data packets to reverse; the >=2 stages must show reversal.
        if t.config['variant'] == 'data-reorder' and capacity >= 2:
            require(number(summary, 'dataReordered') > 0, 'store data reorder injection missing')
            data_lines = collections.defaultdict(list)
            for e in data_ready:
                data_lines[key(e, 'node', 'cpu', 'line')].append(e)
            require(any([number(e, 'orderSeq') for e in sorted(entries, key=position)] !=
                        sorted(number(e, 'orderSeq') for e in entries) for entries in data_lines.values()),
                    'no actual out-of-order store data arrival')
        if t.config['variant'] == 'ack-loss':
            require(number(summary, 'ackLost') > 0 and number(summary, 'ackDuplicated') > 0 and
                    number(summary, 'lateClearTicks') > number(summary, 'oldTombstoneTicks'), 'late/lost/duplicate ACK injection missing')
            require({'ACK_DROP', 'ACK_DUPLICATE', 'LATE_CLEAR'}.issubset({e['phase'] for e in stage_events}) and
                    any(e['phase'] == 'LATE_CLEAR' and number(e, 'delayTicks') > number(summary, 'oldTombstoneTicks')
                        for e in stage_events), 'missing actual lost/duplicate/late-Clear queue events')


def check_relay(t):
    require(len(t.role_pes) >= 3, 'relay requires three actual PEs')
    disk = hasattr(t, 'db')
    if disk:
        histories = DiskGroups(t, 'ORDER-RELAY', ('stage', 'iteration'), lambda e: 'phase' in e)
        require(len(histories) == len(t.stages()) * t.rounds and all(
            s in t.stages() and 0 <= int(r) < t.rounds for s, r in histories), 'missing/extra cumulative causal histories')
    else:
        histories = collections.defaultdict(list)
        for e in t.get('ORDER-RELAY'):
            if 'phase' in e:
                histories[(e['stage'], number(e, 'iteration'))].append(e)
        require(set(histories) == {(stage, r) for stage in t.stages() for r in range(t.rounds)},
                'missing/extra cumulative causal histories')
    for stage in t.stages():
        if disk:
            guest = t.db.execute("""SELECT payload FROM events WHERE tag='ORDER-RELAY'
                AND json_extract(payload,'$.stage')=? AND json_extract(payload,'$.phase') IS NULL
                ORDER BY CAST(json_extract(payload,'$.iteration') AS INTEGER)""", (stage,))
            count = 0
            for payload, in guest:
                e = json.loads(payload)
                require(number(e, 'iteration') == count, 'missing/extra ' + stage + ' relay result')
                require(e['flag'] == '1' and e['value'] == '1' and e.get('errors', '0') == '0', 'forbidden cumulative relay result')
                count += 1
            require(count == t.rounds, 'missing/extra ' + stage + ' relay result')
        else:
            guest = [e for e in t.get('ORDER-RELAY') if e.get('stage') == stage and 'phase' not in e]
            complete_rounds(guest, t.rounds, 'iteration', stage + ' relay result')
            require(all(e['flag'] == '1' and e['value'] == '1' and e.get('errors', '0') == '0' for e in guest),
                    'forbidden cumulative relay result')
        for r in range(t.rounds):
            events = histories[(stage, str(r) if disk else r)]
            if any(e['phase'] == 'ROLE' for e in events):
                roles = indexed(events, ('role',), 'relay execution role')
                require(set(roles) == {('0',), ('1',), ('2',)} and
                        all(e['phase'] == 'ROLE' and e['entry'] == stage and
                            number(e, 'errors') == 0 for e in events), 'missing/invalid relay role receipts')
                require(all((number(e, 'node'), number(e, 'cpu')) ==
                            next((number(a, 'node'), number(a, 'cpu')) for a in t.roles if a['role'] == e['role'])
                            for e in events), 'relay receipt differs from actual execution role')
                home = (r + number(t.config, 'seed')) % t.nodes
                require(all(number(e, 'xHome') == home and number(e, 'yHome') == (home + 1) % t.nodes and
                            number(e, 'xSocket') == r % t.sockets for e in events), 'relay address rotation mismatch')
                require(number(roles[('1',)], 'acquiredY') == 1 and
                        number(roles[('1',)], 'rmwOld') == 0 and
                        number(roles[('2',)], 'flag') == number(roles[('2',)], 'value') == 1,
                        'forbidden cumulative relay execution values')
                continue
            names = ('WRITE_X', 'RELEASE_Y', 'ACQUIRE_Y', 'RELEASE_Z', 'ACQUIRE_Z', 'READ_X')
            p = phase_map(events, names)
            require(all(e.get('clockAligned') == '1' for e in p.values()), 'relay causal timestamps lack aligned clock proof')
            require(all(position(p[a]) < position(p[b]) for a, b in zip(names, names[1:])), 'relay causal chain reversed')
            require(len({key(p[n], 'node', 'cpu') for n in ('WRITE_X', 'ACQUIRE_Y', 'READ_X')}) == 3,
                    'relay stages do not execute on three PEs')
            require(p['ACQUIRE_Y']['readsFrom'] == p['RELEASE_Y']['storeId'] and
                    p['ACQUIRE_Z']['readsFrom'] == p['RELEASE_Z']['storeId'] and p['READ_X']['value'] == '1',
                    'relay missing cumulative reads-from edge')
            require(p['RELEASE_Z']['parentAcquire'] == p['ACQUIRE_Y']['accessId'], 'relay release lost acquired predecessor')
            if stage in ('lse', 'llsc'):
                require(p['RELEASE_Z']['entry'] == stage and p['RELEASE_Z']['acquire'] == '1' and
                        p['RELEASE_Z']['release'] == '1' and p['RELEASE_Z']['success'] == '1', 'RMW relay lacks actual AR commit')


def check_exit(t):
    # Shared endpoint validator also keeps requester Clear and pending grants
    # visible when every Home counter is already zero.
    from protocol_watchdog import Progress
    c = t.config
    cpus_per_node = int(c.get('cpus_per_node', '4'))
    expected = dict(nodes=list(range(t.nodes)), sockets=t.sockets,
                    cpus_per_node=cpus_per_node, strict=True)
    if 'expected_homes' in c:
        expected['homes'] = sorted(csv(c['expected_homes']))
    if 'expected_cpus' in c:
        expected['cpus'] = sorted(csv(c['expected_cpus']))
    p = Progress(0, expected=expected)
    for line in t.lines:
        # Only state/endpoint events: this is not a second liveness execution.
        if any('[' + tag + ']' in line for tag in ('UBCC-STATE', 'HOME-STATE', 'CPU-STATE', 'EP-STATE', 'NODE-STATE')):
            p.consume('checker', line, 0)
    error = p.finish()
    require(error is None, error or '')


def verify(tc, logs, *, manifest=None, require_model=True):
    """Return (passed, message, failures), directly usable by verify_testcase."""
    errors = []
    try:
        memory_limit()
        require(tc in SUPPORTED, 'unsupported Phase1 testcase')
        t = Trace(tc, logs, manifest)
        t.results()
        if tc in (254, 264):
            check_single_model(t)
        if tc in (256, 257, 258, 259):
            check_litmus(t)
            if require_model:
                errors.extend(model_errors(t.config.get('model_receipt')))
        elif tc == 254:
            check_monitor(t)
        elif tc in (260, 264):
            check_fence_history(t, scope=tc == 264)
        elif tc == 261:
            check_store_history(t)
        elif tc == 262:
            check_queue(t)
        elif tc == 263:
            check_relay(t)
        check_exit(t)
    except (OSError, EOFError, sqlite3.Error, MemoryError) as error:
        raise ToolingError(type(error).__name__ + ': ' + str(error)) from error
    except (KeyError, ValueError, TypeError) as error:
        errors.append(str(error) or error.__class__.__name__)
    finally:
        if 't' in locals(): t.close()
    return not errors, ('FAILED: ' + '; '.join(errors) if errors else
                        'PASSED: TC%d exact architecture/causal/endpoint contract' % tc), [
                            {'raw': error} for error in errors]


verify_memory_order = verify
