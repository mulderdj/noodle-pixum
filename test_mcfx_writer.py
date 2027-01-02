import os
import shutil
import sqlite3

import pytest
from lxml import etree
from PIL import Image

from mcfx_writer import BLOB_SIZE, END_TAG, Album

TEMPLATE = os.environ['MCFX_TEMPLATE']  # see conftest.py


def read(path):
    with sqlite3.connect(path) as db:
        files = dict(db.execute('SELECT Filename, Data FROM Files'))
        app_id = db.execute('PRAGMA application_id').fetchone()[0]
        assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
    data = files['data.mcf']
    return files, etree.fromstring(data[:data.index(END_TAG) + len(END_TAG)]), app_id


def photo(path, size=(3000, 2000), orientation=None):
    exif = Image.Exif()
    if orientation:
        exif[274] = orientation
    Image.new('RGB', size, 'red').save(path, exif=exif)
    return path


def test_round_trip(tmp_path):
    (tmp_path / 'b').mkdir()
    one, two = photo(tmp_path / 'My ä photo.jpg'), photo(tmp_path / 'b' / 'My ä photo.jpg')
    album = Album(TEMPLATE)
    width, _ = album.page_size(1)
    album.add_photo(1, one, 10, 20, 100, 100)
    album.add_photo(2, two, 10, 20, 90, 60)
    album.add_photo(3, one, 10, 20, 90, 60)
    album.add_text(3, 'Tom & <Anna>\n\nÉté ]]> €', 10, 100, 80, 20)
    files, root, app_id = read(album.save(tmp_path / 'out.mcfx'))
    _, before, template_id = read(TEMPLATE)

    assert app_id == template_id
    assert len(files['data.mcf']) == BLOB_SIZE
    assert len(files) == 4  # layout, key, two distinct photos
    assert root.get('folderID') != before.get('folderID')
    assert root.get('folderID').encode() in files['folderid.xml']
    for image in root.iter('image'):
        assert image.get('filename').removeprefix('safecontainer:/') in files

    first = next(p for p in root.iter('page') if p.get('type') == 'emptypage')
    assert float(first.find('area/position').get('left')) == pytest.approx(width * 10 + 100)
    spread = next(p for p in root.iter('page') if p.get('pagenr') == '2')
    assert len(spread.findall('area')) == 3
    assert 'Tom &amp; &lt;Anna&gt;' in spread.findtext('area/text')


@pytest.mark.parametrize('orientation,expected', [(1, (-250, 0)), (6, (0, -250))])
def test_crop_is_centred(tmp_path, orientation, expected):
    album = Album(TEMPLATE)
    album.add_photo(1, photo(tmp_path / 'p.jpg', orientation=orientation), 0, 0, 100, 100)
    cutout = next(album.root.iter('cutout'))
    assert float(cutout.get('scale')) == 0.5
    assert (float(cutout.get('left')), float(cutout.get('top'))) == expected


def test_rejects_bad_page():
    with pytest.raises(ValueError):
        Album(TEMPLATE).add_text(999, 'x', 0, 0, 10, 10)


def test_looks_stay_within_what_fotowelt_knows(tmp_path):
    album = Album(TEMPLATE)
    album.add_photo(1, photo(tmp_path / 'p.jpg'), 0, 0, 60, 40, radius=500)
    assert {c.get('length') for c in album.root.iter('corner')} == {'200'}
    album.add_text(1, 'One\nTwo\n', 0, 0, 50, 50)
    assert next(album.root.iter('text')).text.count('<p ') == 2
    files, root, _ = read(album.save(tmp_path / 'out.mcfx'))
    assert str(tmp_path).encode() not in files['data.mcf']  # nobody needs to know the folders


def test_keeps_what_it_does_not_know(tmp_path):
    shutil.copy(TEMPLATE, tmp_path / 'new.mcfx')
    with sqlite3.connect(tmp_path / 'new.mcfx') as db:
        db.execute('ALTER TABLE Files ADD COLUMN Extra TEXT')
        db.executemany('INSERT INTO Files (Filename, Data) VALUES (?, ?)', [
            ('settings.bin', b'1'), ('old.jpg', b'2'), ('data.mcf~', b'3')])
    album = Album(tmp_path / 'new.mcfx')
    album.add_photo(1, photo(tmp_path / 'old.jpg'), 0, 0, 60, 40)
    files, _, _ = read(album.save(tmp_path / 'out.mcfx'))
    assert set(files) == {'data.mcf', 'folderid.xml', 'settings.bin', 'old.jpg'}
    assert len(files['old.jpg']) > 1000
