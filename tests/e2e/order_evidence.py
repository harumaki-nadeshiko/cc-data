"""Lossless v2 stream dictionary. Dictionaries are scoped by producer node.

The expanded representation is the original verifier schema, not a new verdict.
Missing/rebound aliases fail closed, including conflicting explicit identities.
"""
import re

STREAM = ('session', 'node', 'cpu', 'contextGeneration')


class Decoder:
    def __init__(self):
        self.streams = {}

    def expand(self, line, values):
        e = dict(values)
        if '[ORDER-STREAM]' in line:
            identity = tuple(e[k] for k in STREAM)
            alias = e['sid']
            if alias in self.streams and self.streams[alias] != identity:
                raise ValueError('rebound evidence sid ' + alias)
            self.streams[alias] = identity
        elif 'sid' in e and any('[' + tag + ']' in line for tag in
                ('ORDER-ACCESS', 'ORDER-OBLIGATION', 'OUTER-ORDER')):
            alias = e.pop('sid')
            if alias not in self.streams:
                raise ValueError('undefined evidence sid ' + alias)
            for k, v in zip(STREAM, self.streams[alias]):
                if k in e and e[k] != v:
                    raise ValueError('conflicting evidence stream ' + k)
                e[k] = v
            if '[OUTER-ORDER]' in line:
                e['generation'] = e['contextGeneration']
                e['seq'] = e['orderSeq']
        return e


def expanded_lines(lines):
    decoder = Decoder()
    for line in lines:
        e = dict(re.findall(r'([A-Za-z_][A-Za-z_0-9]*)=([^\s]+)', line))
        if 'sid' in e and any('[' + tag + ']' in line for tag in
                ('ORDER-STREAM', 'ORDER-ACCESS', 'ORDER-OBLIGATION', 'OUTER-ORDER')):
            e = decoder.expand(line, e)
            if '[ORDER-STREAM]' not in line:
                tag = re.findall(r'\[([A-Z0-9_-]+)\]', line)[-1]
                line = '[' + tag + '] ' + ' '.join(k + '=' + v for k, v in e.items())
        yield line
