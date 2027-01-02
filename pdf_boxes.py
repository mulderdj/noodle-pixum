"""Add to a PDF made by cairo what print shops look for and cairo cannot write: where each page is
cut (TrimBox), how far its bleed goes (BleedBox), and that its colours are sRGB (OutputIntent).

The new versions of the pages go behind the end of the file, as an incremental update; nothing that
is there already moves, so this is quick for a large file too.
"""
import re
import zlib


def _object(file, at, number):
    """The text of one object, which starts at byte `at` of the file."""
    file.seek(at)
    data = file.read(1 << 16)
    found = re.match(rb'%d 0 obj\s(.*?)\sendobj' % number, data, re.S)
    if not found or not found[1].startswith(b'<<'):
        raise ValueError(f'Object {number} of the PDF cannot be read')
    return found[1]


def _places(file):
    """Where every object starts, and the number of the catalogue. Returns also where that table is."""
    size = file.seek(0, 2)
    file.seek(max(0, size - 2048))
    end = file.read()
    start = int(re.search(rb'startxref\s+(\d+)\s+%%EOF\s*$', end)[1])
    file.seek(start)
    table = re.match(rb'xref\n0 (\d+)\n((?:\d{10} \d{5} [nf] ?\r?\n)+)trailer\s*<<(.*?)>>',
                     file.read(), re.S)
    places = [int(line.split()[0]) for line in table[2].splitlines()]
    if len(places) != int(table[1]):
        raise ValueError('The PDF has an incomplete table')
    root, info = (int(re.search(rb'/%s (\d+) 0 R' % name, table[3])[1]) for name in (b'Root', b'Info'))
    return places, root, info, start


def add_boxes(path, trims, profile):
    """`trims` has (left, top, right, bottom) for each page: how much is cut off there, in points."""
    with open(path, 'r+b') as file:
        places, root, info, before = _places(file)
        catalogue = _object(file, places[root], root)
        tree = _object(file, places[int(re.search(rb'/Pages (\d+) 0 R', catalogue)[1])],
                       int(re.search(rb'/Pages (\d+) 0 R', catalogue)[1]))
        pages = [int(n) for n in re.findall(rb'(\d+) 0 R', re.search(rb'/Kids \[(.*?)\]', tree, re.S)[1])]
        if len(pages) != len(trims):
            raise ValueError('The PDF has another number of pages')
        new = {}
        for number, (left, top, right, bottom) in zip(pages, trims):
            text = _object(file, places[number], number)
            box = re.search(rb'/MediaBox \[ 0 0 ([\d.]+) ([\d.]+) \]', text)
            width, height = float(box[1]), float(box[2])
            extra = (f'\n   /BleedBox [ 0 0 {width:g} {height:g} ]\n   /TrimBox [ {left:.4f} '
                     f'{bottom:.4f} {width - right:.4f} {height - top:.4f} ]').encode()
            new[number] = text[:box.end()] + extra + text[box.end():]
        stream = zlib.compress(profile, 9)
        new[len(places)] = (b'<< /N 3 /Length %d /Filter /FlateDecode >>\nstream\n' % len(stream)
                            + stream + b'\nendstream')
        new[root] = catalogue[:2] + (
            b'\n   /OutputIntents [ << /Type /OutputIntent /S /GTS_PDFX /OutputConditionIdentifier '
            b'(sRGB IEC61966-2.1) /RegistryName (http://www.color.org) /Info (sRGB IEC61966-2.1) '
            b'/DestOutputProfile %d 0 R >> ]' % len(places)) + catalogue[2:]
        file.seek(0, 2)
        table = b'xref\n'
        for number, text in sorted(new.items()):
            table += b'%d 1\n%010d 00000 n \n' % (number, file.tell())
            file.write(b'%d 0 obj\n%s\nendobj\n' % (number, text))
        start = file.tell()
        file.write(table + b'trailer\n<< /Size %d\n   /Root %d 0 R\n   /Info %d 0 R\n   /Prev %d\n>>\n'
                   b'startxref\n%d\n%%%%EOF\n' % (len(places) + 1, root, info, before, start))
