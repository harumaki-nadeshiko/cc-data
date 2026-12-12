"""Lossless SNAPSHOT chunk assembly shared by checker, audit and watchdog."""
IDENTITY = ('session', 'node', 'cpu', 'contextGeneration', 'fenceId')
DESCRIPTOR = ('cutSeq', 'kind', 'domain', 'accessClass')


class Snapshots:
    def __init__(self):
        self.pending = {}

    def consume(self, event):
        phase = event.get('phase')
        identity = tuple(event[n] for n in IDENTITY)
        if phase not in ('SNAPSHOT', 'SNAPSHOT-ACCESS'):
            if phase == 'RETURN' and identity in self.pending:
                raise ValueError('incomplete fence snapshot chunks ' + str(identity))
            return event
        if 'chunks' not in event:
            if phase != 'SNAPSHOT':
                raise ValueError('orphan snapshot continuation')
            return event  # historical unchunked evidence stays valid
        count, index = int(event['chunks']), int(event['chunkIndex'])
        total = int(event['totalEntries'])
        if count < 1 or not 0 <= index < count or total < 0 or (phase == 'SNAPSHOT') != (index == 0):
            raise ValueError('invalid fence snapshot chunk index/count')
        values = [] if event['accesses'] == 'none' else event['accesses'].split(',')
        if len(values) > 256 or len(values) != int(event['accessCount']):
            raise ValueError('invalid fence snapshot chunk membership count')
        if index == 0:
            if identity in self.pending:
                raise ValueError('duplicate fence snapshot header')
            self.pending[identity] = (dict(event), [])
        if identity not in self.pending:
            raise ValueError('orphan snapshot continuation')
        header, chunks = self.pending[identity]
        if index != len(chunks) or any(event.get(n) != header.get(n) for n in
                DESCRIPTOR + ('chunks', 'totalEntries', 'clockAligned', 'clockSource')):
            raise ValueError('changed/missing/duplicate fence snapshot chunk')
        chunks.append(values)
        if len(chunks) != count:
            return None
        members = [v for chunk in chunks for v in chunk]
        if len(members) != total or len(set(members)) != total:
            raise ValueError('missing/duplicate fence snapshot members')
        del self.pending[identity]
        header['accesses'] = ','.join(members) or 'none'
        return header


def reassemble(events):
    assembler = Snapshots()
    result = []
    for event in events:
        value = assembler.consume(event) if 'fenceId' in event else event
        if value is not None:
            result.append(value)
    if assembler.pending:
        raise ValueError('incomplete fence snapshot chunks')
    return result
