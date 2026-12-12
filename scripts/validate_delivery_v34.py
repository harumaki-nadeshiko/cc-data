"""Audit v3_4 units, table scaling, percentages and PDF pages in Docker."""
from pathlib import Path
from decimal import Decimal
import re
import zipfile
import xml.etree.ElementTree as ET
import subprocess

OUT = Path('/out')
NS = {'w': 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'}

def document(version, number):
    with zipfile.ZipFile(OUT / f'deliverable{number}_{version}.docx') as z:
        return ET.fromstring(z.read('word/document.xml'))

def text(el):
    return ''.join(x.text or '' for x in el.findall('.//w:t', NS))

def number(s):
    try:
        return Decimal(s.strip().replace(',', ''))
    except Exception:
        return None

old, new = document('v3_3', 3), document('v3_4', 3)
old_tables, new_tables = old.findall('.//w:tbl', NS), new.findall('.//w:tbl', NS)
assert len(old_tables) == len(new_tables)
scaled = 0
for a, b in zip(old_tables, new_tables):
    ac, bc = a.findall('.//w:tc', NS), b.findall('.//w:tc', NS)
    assert len(ac) == len(bc)
    for x, y in zip(ac, bc):
        u, v = number(text(x)), number(text(y))
        if u is not None and v is not None and u != v:
            assert v == u * 2, (text(x), text(y))
            scaled += 1
def percentages(root):
    return [v for p in root.findall('.//w:p', NS)
            for v in re.findall(r'[−–\-]?\d+(?:\.\d+)?%', text(p))]
assert percentages(old) == percentages(new), (percentages(old), percentages(new))
print('Changed pure numeric table cells, all exactly x2:', scaled)
for i in range(1, 4):
    t = text(document('v3_4', i))
    hits = [t[max(0, m.start()-45):m.end()+35] for m in re.finditer(r'(?<![A-Za-z])ns(?![A-Za-z])', t)]
    print('DOCX', i, 'ns exceptions:', hits)
    assert len(hits) == (3 if i == 3 else 0)
    pdf = subprocess.check_output(['pdftotext', '-layout', str(OUT / f'deliverable{i}_v3_4.pdf'), '-']).decode().split('\f')
    pdf = [p for p in pdf if p.strip()]
    count = 0
    for p in pdf:
        s = p
        assert s.strip()
        count += len(re.findall(r'(?<![A-Za-z])ns(?![A-Za-z])', s))
    print('PDF', i, 'pages', len(pdf), 'ns exceptions', count)
    assert count == (3 if i == 3 else 0)
with zipfile.ZipFile(OUT / 'UBCC_testcase_matrix_v3_4.xlsx') as book:
    hits = [(name, s) for name in book.namelist() if name.endswith('.xml')
            for s in ET.fromstring(book.read(name)).itertext()
            if re.search(r'(?<![A-Za-z])ns(?![A-Za-z])|纳秒', s)]
print('XLSX time-unit cells:', hits)
assert not hits
with zipfile.ZipFile(OUT / 'UBCC_testcase_matrix_v3_3.xlsx') as a, zipfile.ZipFile(OUT / 'UBCC_testcase_matrix_v3_4.xlsx') as b:
    for name in a.namelist():
        expected = a.read(name)
        for old, new in [(b'25 ns', b'50 cycle'), (b'119.209ns', b'238.418 cycle'), (b'500ns', b'1000 cycle')]:
            expected = expected.replace(old, new)
        assert b.read(name) == expected
print('PASS')
