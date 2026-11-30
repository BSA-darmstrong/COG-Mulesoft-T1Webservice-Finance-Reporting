"""Minimal read-only .xlsx reader (standard library only). Returns the first worksheet as rows of raw cell strings/None."""
import re
import xml.etree.ElementTree as ET
import zipfile

_M = '{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'


def _col(ref):
    n = 0
    for ch in re.match(r'[A-Z]+', ref).group():
        n = n * 26 + ord(ch) - 64
    return n - 1


def read_rows(path):
    with zipfile.ZipFile(path) as z:
        shared = []
        if 'xl/sharedStrings.xml' in z.namelist():
            for si in ET.fromstring(z.read('xl/sharedStrings.xml')):
                shared.append(''.join(t.text or '' for t in si.iter(_M + 't')))
        root = ET.fromstring(z.read('xl/worksheets/sheet1.xml'))
    for row in root.iter(_M + 'row'):
        cells = {}
        for c in row.findall(_M + 'c'):
            t = c.get('t')
            v = c.find(_M + 'v')
            if t == 'inlineStr':
                val = ''.join(x.text or '' for x in c.iter(_M + 't'))
            elif v is None or v.text is None:
                val = None
            elif t == 's':
                val = shared[int(v.text)]
            else:
                val = v.text
            if val is not None:
                cells[_col(c.get('r'))] = val
        yield int(row.get('r')), cells
