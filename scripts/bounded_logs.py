"""Fixed-space raw-log readers. Offsets refer to original bytes, not decoded text."""
import json
import re
import hashlib
import gzip

CHUNK = 64 * 1024
MAX_LINE = 4 * 1024 * 1024
EXCERPT = 4096


class Record(str):
    """Bounded text plus lossless locator/hash; use pieces() for full payloads."""
    def __new__(cls, text, size, digest, offset=0, number=1, truncated=False):
        value = super().__new__(cls, text)
        value.byte_length, value.sha256 = size, digest
        value.byte_offset, value.line_number = offset, number
        value.truncated = truncated
        return value


class Accumulator:
    """Incremental physical-line reader, bounded even without a final newline."""
    def __init__(self, limit=MAX_LINE):
        self.limit = limit
        self.reset()

    def reset(self):
        self.data = bytearray()
        self.suffix = b''
        self.size = 0
        self.digest = hashlib.sha256()

    def append(self, part):
        self.size += len(part)
        self.digest.update(part)
        if len(self.data) < self.limit:
            self.data.extend(part[:self.limit - len(self.data)])
        self.suffix = (self.suffix + part)[-EXCERPT // 2:]

    def record(self, offset=0, number=1):
        truncated = self.size > self.limit
        data = bytes(self.data)
        if truncated:
            data = data[:EXCERPT // 2] + b' ... ' + self.suffix
        text = data.decode('utf-8', errors='replace')
        if truncated:
            text += ' truncated=1 log_bytes=%d log_sha256=%s' % (self.size, self.digest.hexdigest())
        return Record(text, self.size, self.digest.hexdigest(), offset, number, truncated)

    def feed(self, block):
        for index, part in enumerate(block.split(b'\n')):
            if index:
                yield self.record()
                self.reset()
            self.append(part)


def small_text(path, limit=1024 * 1024):
    opener = gzip.open if str(path).endswith('.oev.gz') else lambda p, mode: p.open(mode)
    with opener(path, 'rb') as stream:
        data = stream.read(limit + 1)
    if len(data) > limit:
        raise ValueError('metadata exceeds byte limit: ' + str(path))
    return data.decode('utf-8', errors='replace')


def small_json(path):
    return json.loads(small_text(path))


def pieces(path):
    """Yield <=64KiB pieces, newline flag, original line offset and number."""
    offset = start = 0
    number = 1
    opener = gzip.open if str(path).endswith('.oev.gz') else lambda p, mode: p.open(mode)
    with opener(path, 'rb') as stream:
        def raw_blocks():
            while True:
                block = stream.read(CHUNK)
                if not block:
                    break
                yield block
        if str(path).endswith('.zst'):
            from zstd_archive import decoded_blocks
            blocks = decoded_blocks(stream)
        else:
            blocks = raw_blocks()
        for block in blocks:
            pos = 0
            while pos < len(block):
                end = block.find(b'\n', pos)
                if end < 0:
                    yield block[pos:], False, start, number
                    offset += len(block) - pos
                    break
                yield block[pos:end], True, start, number
                offset += end - pos + 1
                start = offset
                number += 1
                pos = end + 1


def lines(path, limit=MAX_LINE):
    pending = Accumulator(limit)
    for part, end, offset, number in pieces(path):
        pending.append(part)
        if end:
            yield pending.record(offset, number)
            pending.reset()
    if pending.size:
        yield pending.record(offset, number)


def first_fatal(path):
    window = b''
    source = None
    token = None
    total = 0
    for part, end, offset, number in pieces(path):
        text = window + part
        if source is None and any(suffix in text for suffix in (b'.cc:', b'.hh:', b'.cpp:')):
            match_source = re.search(rb'(?:^|\s)([^\s:]{1,4096}\.(?:cc|hh|cpp)):(\d+):', text)
            if match_source:
                source = (match_source[1].decode(errors='replace'), int(match_source[2]))
        lower = text.lower()
        candidate = b'fatal' in lower or b'panic' in lower
        match = re.search(rb'\b(fatal|panic)\s*:', text, re.I) if candidate else None
        continued = token and re.match(rb'^\s*:', part)
        if match or continued:
            kind = match[1].decode().lower() if match else token
            at = match.start() if match else 0
            begin = max(0, at - EXCERPT // 2) if len(text) > EXCERPT else 0
            excerpt = text[begin:begin + EXCERPT].decode(errors='replace').strip()
            return dict(fatal_file=source[0] if source else None,
                        fatal_line=source[1] if source else None,
                        fatal_message=excerpt, failure_stage=kind,
                        raw_log_path=str(path), byte_offset=offset,
                        line_number=number,
                        message_truncated=total + len(part) > EXCERPT or not end)
        suffix = re.search(rb'\b(fatal|panic)\s*$', text, re.I) if candidate else None
        if suffix:
            token = suffix[1].decode().lower()
        elif not (token and part.isspace()):
            token = None
        total += len(part)
        window = text[-CHUNK:]
        if end:
            window, source, token, total = b'', None, None, 0
    return None


def verifier(path, tc):
    result = dict(passed=False, failed=None)
    if path.is_file():
        for line in lines(path):
            if '>>> TC%d PASSED <<<' % tc in line:
                result['passed'] = True
            if result['failed'] is None and 'FAILED' in line:
                result['failed'] = line[:EXCERPT]
            if 'ERROR(tooling)' in line:
                result['tooling_error'] = line[:EXCERPT]
    return result
