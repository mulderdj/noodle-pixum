"""Makes an empty photo book like Fotowelt saves it, so that all tests run without a real one.

Set MCFX_TEMPLATE to test with a book from Fotowelt itself.
"""
import atexit
import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from mcfx_writer import _pad


def build_synthetic_mcfx(path, pages=26, width=205, height=270, cover_width=420,
                         cover_height=274):
    def page(kind, number, w, h, area=''):
        return (f'<page type="{kind}" pagenr="{number}"><bundlesize width="{w * 10:g}" '
                f'height="{h * 10:g}"/>{area}</page>')
    folder_id = '11111111-2222-4333-8444-555555555555'
    layout = ''.join([
        '<?xml version="1.0" encoding="UTF-8"?>',
        f'<fotobook folderID="{folder_id}" article_name="Large%20Portrait" productname="ALB98">',
        '<project projectID="x" projectIDCreatedEpoch="0"/><savingVersion savetime=""/>',
        '<articleConfig productvariant_visiblename="Matte"/><fotoRelationships/>',
        page('fullcover', 0, cover_width, cover_height,
             '<area areatype="spinetextarea"><position height="2700" left="2050" rotation="0" '
             'top="20" width="100" zposition="7000"/></area>'),
        page('emptypage', 0, 2 * width, height),
        *(page('normalpage', n, 2 * width, height) for n in range(1, pages + 1)),
        '</fotobook>'])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('PRAGMA application_id = 1128617797')
        db.execute('CREATE TABLE Files(Filename TEXT PRIMARY KEY,Data BLOB,LastModified INTEGER)')
        db.executemany('INSERT INTO Files VALUES (?, ?, 0)', [
            ('data.mcf', _pad(layout.encode())),
            ('folderid.xml', f'<folder id="{folder_id}"/>'.encode())])
    return path


if not os.environ.get('MCFX_TEMPLATE'):
    # Before the tests are collected, because they read the variable when they are imported.
    _folder = tempfile.mkdtemp(prefix='mcfx-')
    atexit.register(shutil.rmtree, _folder, ignore_errors=True)
    os.environ['MCFX_TEMPLATE'] = str(build_synthetic_mcfx(Path(_folder) / 'template.mcfx'))
