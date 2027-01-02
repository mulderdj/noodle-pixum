#!/usr/bin/env python3
"""Write Pixum/CEWE Fotowelt .mcfx photo book projects from a template project.

An .mcfx is an SQLite file with one table, Files(Filename, Data, LastModified).
`data.mcf` is the layout XML; photos sit beside it. Layout units are 0.1 mm.
Page content is stored on the left-hand page of each spread, in spread coordinates.
Product, paper and page count come from the template, saved once in Fotowelt.

CLI: mcfx_writer.py template.mcfx album.json out.mcfx
"""
import argparse
import html
import json
import os
import re
import shutil
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path
from urllib.parse import unquote

from lxml import etree
from PIL import Image

END_TAG = b'</fotobook>'
BLOB_SIZE = 4 * 1024 * 1024  # Fotowelt reserves this much for data.mcf
KEEP_AREAS = {'spinetextarea', 'spinelogoarea'}
ALIGN = {'left': 'ALIGNLEFT', 'center': 'ALIGNHCENTER', 'right': 'ALIGNRIGHT'}
VALIGN = {'top': 'ALIGNTOP', 'middle': 'ALIGNVCENTER', 'bottom': 'ALIGNBOTTOM'}


def _num(value):
    return f'{value:.6g}'


def _pad(xml):
    """Terminate and fill the document the way Fotowelt does."""
    data = xml + b'\r\n\0'
    size = -(-len(data) // BLOB_SIZE) * BLOB_SIZE
    return data.ljust(size, b'\xfb')


PICTURES = '.jpg', '.jpeg', '.png', '.heic', '.tif', '.tiff', '.webp', '.bmp', '.gif'


def _check(db):
    """Only the one table that Fotowelt makes: triggers and views would run code of a stranger."""
    db.execute('PRAGMA trusted_schema = OFF')
    for kind, name, sql in db.execute('SELECT type, name, sql FROM sqlite_master'):
        if (kind, name) != ('table', 'Files') and kind != 'index' \
                and not name.startswith('sqlite_') or 'VIRTUAL' in (sql or '').upper().split()[:3]:
            raise ValueError(f'Unexpected {kind} {name!r} in the book')


class Album:
    def __init__(self, template, clear=True):
        self.template = Path(template)
        uri = self.template.resolve().as_uri() + '?mode=ro'
        with closing(sqlite3.connect(uri, uri=True)) as db:
            _check(db)
            row = db.execute("SELECT Data FROM Files WHERE Filename='data.mcf'").fetchone()
            names = [r[0] for r in db.execute('SELECT Filename FROM Files')]
        if row is None or END_TAG not in row[0]:
            raise ValueError(f'{template} has no usable data.mcf layout')
        xml = row[0][:row[0].index(END_TAG) + len(END_TAG)]
        parser = etree.XMLParser(strip_cdata=False, resolve_entities=False, huge_tree=True)
        self.root = etree.fromstring(xml, parser)
        self.photos = {}  # source path -> name inside the .mcfx
        if clear:
            for page in self.root.iter('page'):
                for area in page.findall('area'):
                    if area.get('areatype') not in KEEP_AREAS:
                        page.remove(area)
            relations = self.root.find('fotoRelationships')
            if relations is not None:
                relations[:] = []
        used = {(i.get('filename') or '').rpartition('/')[2] for i in self.root.iter('image')}
        # Anything else in the file stays, because Fotowelt may need it.
        self._unused = ['data.mcf~'] + [n for n in names if clear and n not in used
                                        and n.lower().endswith(PICTURES)]
        self._names = {n.casefold() for n in names if n not in self._unused}

    @property
    def product(self):
        """The product chosen in Fotowelt, such as "Large, matte photo paper (ALB98)"."""
        name, code = (self.root.get(key) or '' for key in ('article_name', 'productname'))
        settings = self.root.find('.//articleConfig')
        variant = settings.get('productvariant_visiblename') if settings is not None else ''
        name = ', '.join(part for part in (unquote(name).strip(), variant) if part)
        return f'{name} ({code})' if name and code else name or code

    @property
    def page_count(self):
        return max(int(p.get('pagenr')) for p in self.root.iter('page')
                   if p.get('type') == 'normalpage')

    def page_size(self, page=1):
        """(width, height) in mm of one page, or of the whole wrap for 'cover'."""
        holder, _ = self._holder(page)
        size = holder.find('bundlesize')
        width, height = float(size.get('width')) / 10, float(size.get('height')) / 10
        return (width if page == 'cover' else width / 2), height

    def _holder(self, page):
        """Return the XML page that stores `page`, and its x offset in layout units."""
        if page == 'cover':
            return next(p for p in self.root.iter('page') if p.get('type') == 'fullcover'), 0
        if isinstance(page, str) and page.startswith('spread:'):
            # Whole-spread coordinates, named after the left-hand page (0 = inside cover).
            left = int(page[7:])
            if left % 2 or not 0 <= left <= self.page_count:
                raise ValueError(f'{page!r} is not a spread of this book')
            return self._left_page(left), 0
        if not isinstance(page, int) or not 1 <= page <= self.page_count:
            raise ValueError(f'Page {page!r} is not "cover" or 1-{self.page_count}')
        holder = self._left_page(page - page % 2)
        half = float(holder.find('bundlesize').get('width')) / 2
        return holder, half if page % 2 else 0

    def _left_page(self, left):
        kind = 'emptypage' if left == 0 else 'normalpage'
        return next(p for p in self.root.iter('page')
                    if p.get('type') == kind and int(p.get('pagenr')) == left)

    def _area(self, page, kind, box, rotation, base_z, z=None):
        x, y, width, height = (float(v) * 10 for v in box)
        if width <= 0 or height <= 0:
            raise ValueError('Width and height must be positive')
        holder, offset = self._holder(page)
        if z is None:
            z = self._next_z(holder, base_z)
        area = etree.Element('area', areatype=kind)
        etree.SubElement(area, 'position', height=_num(height), left=_num(x + offset),
                         rotation=_num(rotation), top=_num(y), width=_num(width),
                         zposition=str(z))
        etree.SubElement(area, 'decoration')
        holder.append(area)
        return area, width, height

    @staticmethod
    def _next_z(holder, base_z):
        used = [int(float(p.get('zposition', 0))) for p in holder.iterfind('area/position')]
        return max([v for v in used if base_z <= v < base_z + 1000], default=base_z - 1) + 1

    @staticmethod
    def _decorate(area, border=None, radius=0, opacity=1, shadow=False):
        """`border` is (width mm, '#rrggbb'); `radius` is in mm."""
        node = area.find('decoration')
        if opacity < 1:
            node.set('alpha', _num(opacity))
        if border and border[0] > 0:
            etree.SubElement(node, 'border', applySpotColor='0', color='#ff' + border[1][1:],
                             enabled='1', gap='10', position='outside',
                             width=_num(border[0] * 10))
        if shadow:
            etree.SubElement(node, 'shadow', shadowAngle='135', shadowBlurNew='4',
                             shadowDistance='10', shadowEnabled='1', shadowIntensity='51',
                             shadowWidthInMM='1.5')
        if radius > 0:
            corners = etree.SubElement(node, 'corners', enabled='yes')
            for where in ('top-left', 'bottom-left', 'top-right', 'bottom-right'):
                etree.SubElement(corners, 'corner', length=_num(radius * 10),
                                 shape='convex', where=where)

    def _store(self, path):
        path = Path(path).resolve()
        if path not in self.photos:
            stem = re.sub(r'[^A-Za-z0-9_-]+', '_', path.stem) or 'photo'
            suffix = path.suffix.lower()
            name, n = stem + suffix, 1
            while name.casefold() in self._names:
                n += 1
                name = f'{stem}_{n}{suffix}'
            self._names.add(name.casefold())
            self.photos[path] = name
        return self.photos[path]

    def add_photo(self, page, path, x, y, width, height, focus=(0.5, 0.5), rotation=0,
                  zoom=1, z=None, enhance=True, **decoration):
        """Fill the box (mm) with the photo. `focus` picks which part survives the crop.

        `enhance` lets Pixum's own automatic photo correction work on it.
        """
        with Image.open(path) as image:
            if image.format not in ('JPEG', 'PNG'):
                raise ValueError(f'{path}: use JPEG or PNG, not {image.format}')
            px, py = image.size
            if image.getexif().get(274, 1) >= 5:  # EXIF: stored sideways
                px, py = py, px
        area, w, h = self._area(page, 'imagearea', (x, y, width, height), rotation, 100, z)
        decoration['radius'] = min(decoration.get('radius', 0), width / 2, height / 2)
        self._decorate(area, **decoration)
        scale = max(w / px, h / py) * max(1, zoom)
        name = self._store(path)
        image = etree.SubElement(area, 'image', filename=f'safecontainer:/{name}',
                                 useABK='1' if enhance else '0')
        etree.SubElement(image, 'cutout', left=_num(min(0, (w - px * scale) * focus[0])),
                         scale=_num(scale), top=_num(min(0, (h - py * scale) * focus[1])))
        etree.SubElement(image, 'quality', noise='100', sharpness='100', texture='100')
        return 254 / scale  # effective print resolution in dpi

    def add_text(self, page, text, x, y, width, height, font='Arial', size=12,
                 color='#000000', align='left', bold=False, rotation=0,
                 italic=False, valign='top', z=None):
        if not re.fullmatch(r'#[0-9a-fA-F]{6}', color):
            raise ValueError('Colour must look like #1a2b3c')
        if not re.fullmatch(r'[\w .-]+', font):
            raise ValueError(f'Unsupported font name {font!r}')
        text = re.sub(r'[\x00-\x08\x0b-\x1f\ufffe\uffff]', '', text)  # not allowed in XML
        alignment = f'{VALIGN[valign]},{ALIGN[align]}'
        style = 'italic' if italic else 'normal'
        area, _, _ = self._area(page, 'textarea', (x, y, width, height), rotation, 7000, z)
        weight = 700 if bold else 400
        zero = ' margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px;'
        body = ''.join(
            f'<p align="{align}" style="{zero} -qt-block-indent:0; text-indent:0px; '
            f'line-height:100%;"><span style=" color:{color};">'
            f'{html.escape(line) or "<br />"}</span></p>' for line in text.removesuffix('\n').split('\n'))
        markup = (
            '<!DOCTYPE HTML PUBLIC "-//W3C//DTD HTML 4.0//EN" '
            '"http://www.w3.org/TR/REC-html40/strict.dtd"><html><head>'
            '<meta name="qrichtext" content="1" /><style type="text/css">'
            'p, li { white-space: pre-wrap; }</style></head>'
            f'<body style=" font-family:\'{font}\'; font-size:{size}pt; font-weight:{weight}; '
            f'font-style:{style}; letter-spacing:0px;"><table style="-qt-table-type: root;'
            f'{zero}"><tr><td style="border: none;">{body}</td></tr></table></body></html>')
        node = etree.SubElement(area, 'text', applySpotColor='0', areaTextType='content')
        node.text = etree.CDATA(markup)
        etree.SubElement(node, 'outline', width='0')
        etree.SubElement(
            node, 'textFormat', Alignment=alignment, IndentMargin='0',
            VerticalIndentMargin='0', backgroundColor='#00000000',
            font=f'{font},{size},-1,5,{75 if bold else 50},{int(italic)},0,0,0,0',
            foregroundColor='#ff' + color[1:], hasOutline='0', hyphenation='0',
            letterSpacing='0', lineHeight='100')

    def save(self, output):
        output = Path(output)
        if output.resolve() == self.template.resolve():
            raise ValueError('Refusing to overwrite the template')
        now = time.time()
        folder_id = str(uuid.uuid4())
        old_id = self.root.get('folderID')
        self.root.set('folderID', folder_id)
        project = self.root.find('project')
        if project is not None:
            project.set('projectID', str(uuid.uuid4()))
            project.set('projectIDCreatedEpoch', str(int(now)))
        saving = self.root.find('savingVersion')
        if saving is not None:
            saving.set('savetime', time.strftime('%Y-%m-%d %H:%M', time.localtime(now)))
        for page in self.root.iter('page'):  # Fotowelt lists areas from back to front
            areas = sorted(page.findall('area'),
                           key=lambda a: float(a.find('position').get('zposition', 0)))
            for area in areas:
                page.append(area)
        relations = self.root.find('fotoRelationships')
        if relations is not None:
            known = {node.get('id') for node in relations.iterfind('foto/foto')}
            for name in self.photos.values():
                if f'safecontainer:/{name}' not in known:
                    source = etree.SubElement(relations, 'foto', id=f'file:///{name}')
                    etree.SubElement(source, 'foto', id=f'safecontainer:/{name}',
                                     nature='RELATIONSHIP_ONE_TO_ONE_COPY')
        xml = etree.tostring(self.root, encoding='UTF-8', xml_declaration=True)
        xml = xml.replace(b"<?xml version='1.0' encoding='UTF-8'?>",
                          b'<?xml version="1.0" encoding="UTF-8"?>', 1)

        # Copying the template keeps its SQLite application_id and schema.
        partial = output.with_name(output.name + '.part')
        shutil.copyfile(self.template, partial)
        try:
            with closing(sqlite3.connect(partial)) as db:
                # No journal needed: a file that fails is thrown away.
                db.execute('PRAGMA trusted_schema = OFF')
                db.execute('PRAGMA journal_mode=OFF')
                db.execute('PRAGMA synchronous=OFF')
                with db:
                    db.executemany('DELETE FROM Files WHERE Filename=?',
                                   [(name,) for name in self._unused])
                    db.execute("UPDATE Files SET Data=? WHERE Filename='data.mcf'", (_pad(xml),))
                    key = db.execute("SELECT Data FROM Files WHERE Filename='folderid.xml'").fetchone()
                    if key and old_id:
                        db.execute("UPDATE Files SET Data=?, LastModified=? "
                                   "WHERE Filename='folderid.xml'",
                                   (key[0].replace(old_id.encode(), folder_id.encode()),
                                    int(now * 1000)))
                db.execute('VACUUM')  # before the photos go in, so that they are written once
                with db:
                    for path, name in self.photos.items():
                        db.execute('INSERT INTO Files (Filename, Data, LastModified) VALUES (?, ?, ?)',
                                   (name, path.read_bytes(), int(path.stat().st_mtime * 1000)))
            os.replace(partial, output)
        finally:
            partial.unlink(missing_ok=True)
        return output


def build(template, spec_path, output):
    spec_path = Path(spec_path)
    album = Album(template)
    for item in json.loads(spec_path.read_text(encoding='utf-8'))['items']:
        item = dict(item)
        page = item.pop('page')
        if 'photo' in item:
            path = spec_path.parent / item.pop('photo')
            dpi = album.add_photo(page, path, **item)
            if dpi < 150:
                print(f'Warning: page {page}, {path.name} prints at only {dpi:.0f} dpi')
        else:
            album.add_text(page, item.pop('text'), **item)
    return album.save(output)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description='Build a Fotowelt .mcfx project')
    cli.add_argument('template')
    cli.add_argument('album', help='JSON file listing photos and texts')
    cli.add_argument('output')
    args = cli.parse_args()
    print('Saved', build(args.template, args.album, args.output))
