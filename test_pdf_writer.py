"""The pages drawn for other shops. No .mcfx template is needed."""
import io
import re
import shutil
import subprocess
import zipfile

import pytest
from PIL import Image, ImageCms

import exporter
import pdf_writer
from shops import SHOPS

BOOK = {'pages': 26, 'width': 280, 'height': 210, 'coverWidth': 570, 'coverHeight': 214}


def item(kind, **values):
    return {'id': 'i', 'type': kind, 'x': 10, 'y': 10, 'w': 90, 'h': 60, 'r': 0, 'asset': None,
            'fx': .5, 'fy': .5, 'zoom': 1, 'borderWidth': 0, 'borderColor': '#ffffff',
            'radius': 0, 'opacity': 1, 'shadow': False, 'text': '', 'font': 'Arial', 'size': 14,
            'color': '#000000', 'align': 'left', 'valign': 'top', 'bold': False, 'italic': False,
            **values}


def album(shop, **values):
    spreads = {key: {'background': {'left': None, 'right': None, 'images': {}}, 'items': []}
               for key in ['cover', *map(str, range(0, BOOK['pages'] + 1, 2))]}
    goal = {'shop': shop, **{k: v for k, v in SHOPS[shop].items() if k in (
        'format', 'layout', 'cover', 'inner', 'bleed', 'coverBleed')},
        'width': 280, 'height': 210, 'coverWidth': 570, 'coverHeight': 210, **values}
    return {'book': BOOK, 'print': goal, 'spreads': spreads}


def make(data, folder, **files):
    data = pdf_writer.fitted(data)
    sheets = pdf_writer.Sheets(data, folder, 2)
    prints = {(name, exporter.PLAIN): path for name, path in files.items()}
    warnings = exporter.build(sheets, data, prints, folder, folder / 'export', (), sheets.bleeds)
    return sheets, warnings


def photo(path, size=(600, 400), color='navy', **options):
    Image.new('RGB', size, color).save(path, **options)
    return path


def sizes(path):
    """The pages of a PDF, in mm."""
    boxes = re.findall(rb'/MediaBox \[ 0 0 ([\d.]+) ([\d.]+) \]\s+/BleedBox', path.read_bytes())
    return [tuple(round(float(v) / pdf_writer.MM, 1) for v in box) for box in boxes]


def pages(data, folder, **files):
    """Every page as a picture."""
    data['print']['format'] = 'jpg'
    make(data, folder, **files)
    with zipfile.ZipFile(folder / 'export.zip') as made:
        return {n[:-4]: Image.open(io.BytesIO(made.read(n))) for n in made.namelist()}


@pytest.mark.parametrize('shop, count, size, cover', [
    ('flexilivre', 28, (280, 210), None),
    ('saal', 14, (566, 216), (576, 216)),
    ('whitewall', 28, (283, 216), (590, 230)),
    ('blurb', 26, (283.2, 216.4), (576.4, 216.4)),
    ('own', 26, (286, 216), (576, 216))])
def test_pages_are_what_the_shop_wants(tmp_path, shop, count, size, cover):
    sheets, _ = make(album(shop), tmp_path)
    assert sizes(tmp_path / 'export.pdf') == [size] * count
    assert sheets.files == (['.pdf', '-cover.pdf'] if cover else ['.pdf'])
    if cover:
        assert sizes(tmp_path / 'export-cover.pdf') == [cover]
    assert any('2 white pages' in n for n in sheets.notes) == (shop == 'whitewall')


def test_photos_go_in_untouched(tmp_path):
    data = album('flexilivre')
    data['spreads']['2']['items'] = [
        item('photo', asset='a'), item('photo', asset='a', r=20, radius=5, x=150),
        item('photo', asset='b', opacity=.5, shadow=True, borderWidth=2, y=100)]
    a, b = photo(tmp_path / 'a.jpg'), photo(tmp_path / 'b.jpg', color='red')
    make(data, tmp_path, a=a, b=b)
    made = (tmp_path / 'export.pdf').read_bytes()
    for path in (a, b):
        assert made.count(path.read_bytes()) == 1


def test_other_colour_profiles_and_sideways_photos_are_redrawn(tmp_path):
    wide = ImageCms.ImageCmsProfile(ImageCms.createProfile('LAB')).tobytes()
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()
    usual = photo(tmp_path / 'usual.jpg', icc_profile=srgb)
    assert pdf_writer._usable(usual, tmp_path, 1) == usual
    assert pdf_writer._usable(photo(tmp_path / 'w.jpg', icc_profile=wide), tmp_path, 1) \
        != tmp_path / 'w.jpg'
    exif = Image.Exif()
    exif[274] = 6
    with Image.open(pdf_writer._usable(photo(tmp_path / 'e.jpg', exif=exif), tmp_path, 1)) as up:
        assert up.size == (400, 600)
    with Image.open(pdf_writer._usable(usual, tmp_path, .5)) as small:
        assert small.size == (300, 200)


def test_every_page_shows_its_own_half(tmp_path):
    data = album('photobox')
    data['spreads']['2'] = {'background': {'left': '#ff0000', 'right': '#0000ff', 'images': {}},
                            'items': [item('shape', color='#00ff00', x=270, w=20)]}
    data['spreads']['cover']['items'] = [item('shape', color='#123456', x=300, w=260)]
    made = pages(data, tmp_path)
    assert len(made) == 28 and list(made)[0] == 'cover-front' and list(made)[-1] == 'cover-back'
    left, right = made['002'], made['003']
    assert left.size == (3307, 2480)
    dots = 300 / 25.4

    def near(image, x, y, color):
        found = image.getpixel((round(x * dots), round(y * dots)))
        assert all(abs(a - b) < 6 for a, b in zip(found, color)), found
    near(left, 100, 150, (255, 0, 0))
    near(left, 275, 40, (0, 255, 0))
    near(right, 5, 40, (0, 255, 0))
    near(right, 100, 150, (0, 0, 255))
    near(made['cover-front'], 140, 40, (0x12, 0x34, 0x56))
    near(made['cover-back'], 140, 40, (255, 255, 255))


def test_border_shadow_and_opacity(tmp_path):
    data = album('photobox')
    data['spreads']['2']['items'] = [
        item('photo', asset='a', borderWidth=3, borderColor='#00ff00', shadow=True, opacity=.5)]
    page = pages(data, tmp_path, a=photo(tmp_path / 'a.jpg', color='black'))['002']

    def at(x, y):
        return page.getpixel((round(x * 300 / 25.4), round(y * 300 / 25.4)))
    assert all(abs(v - 128) < 4 for v in at(50, 40))  # nothing of the shadow shines through
    red, green, blue = at(8.5, 40)
    assert green > 250 and abs(red - 128) < 4 and abs(blue - 128) < 4
    assert max(at(5, 40)) > 250 > max(at(103.8, 40))  # the shadow falls to the right


def test_text_wraps_and_is_placed(tmp_path):
    data = album('photobox')
    data['spreads']['2']['items'] = [
        item('text', text='word ' * 40, x=10, y=10, w=60, h=100),
        item('text', text='Low\n', x=100, y=100, w=60, h=50, align='right', valign='bottom')]
    page = pages(data, tmp_path)['002'].convert('L').point(lambda v: 255 * (v < 128))

    def ink(*box):
        return page.crop([round(v * 300 / 25.4) for v in box]).getbbox()
    left, top, right, bottom = (v * 25.4 / 300 for v in ink(0, 0, 90, 120))
    assert 9.8 < left < 11 and 10 < top < 13 and 55 < right <= 60 + 10
    assert 20 < bottom < 70  # more than one line
    left, top, right, bottom = (v * 25.4 / 300 for v in ink(90, 90, 200, 160))
    assert 158 < left + (right - left) + 90 <= 160.1 and 146 < bottom + 90 < 150


def test_warns_about_characters_and_keeps_fonts_inside(tmp_path):
    data = album('flexilivre')
    data['spreads']['2']['items'] = [item('text', text='Zomer', font=f) for f in pdf_writer.FONTS]
    data['spreads']['4']['items'] = [item('text', text='\U0010fffd')]
    _, warnings = make(data, tmp_path)
    assert [w['page'] for w in warnings] == ['4']
    made = (tmp_path / 'export.pdf').read_bytes()
    for font in pdf_writer.FONTS.values():
        assert font.replace(' ', '').encode() in made


def test_a_large_file_gets_smaller_photos(tmp_path, monkeypatch):
    monkeypatch.setitem(SHOPS['flexilivre'], 'limit', .5)
    data = album('flexilivre')
    data['spreads']['2']['items'] = [item('photo', asset='a')]
    path = tmp_path / 'a.jpg'
    Image.effect_noise((3000, 2000), 60).convert('RGB').save(path)
    sheets, _ = make(data, tmp_path, a=path)
    assert 'smaller' in sheets.notes[0]
    assert (tmp_path / 'export.pdf').stat().st_size < path.stat().st_size / 2


def test_editor_shows_the_fonts_that_are_printed():
    folder = pdf_writer.Path(pdf_writer.__file__).parent / 'static'
    listed = (folder / 'draw.js').read_text('utf-8').split('PRINTED = {')[1].split('}')[0]
    pairs = re.findall(r"(?:'([^']+)'|(\w+)): '([^']+)'", listed)
    assert {a or b: c for a, b, c in pairs} == pdf_writer.FONTS
    css = (folder / 'style.css').read_text('utf-8')
    for name in re.findall(r'fonts/print/[\w-]+\.ttf', css):
        assert (folder / name).exists()
    assert all(f"'{font}'" in css for font in pdf_writer.FONTS.values())



def test_many_pages_of_text_at_once(tmp_path):
    data = album('photobox')
    for n, spread in enumerate(data['spreads'].values()):
        spread['items'] = [item('text', text=f'Chapter {n} ' * 30, x=x, y=10, w=90, h=150,
                                font=font, bold=n % 2 == 0)
                           for x, font in ((10, 'Georgia'), (110, 'Arial'), (300, 'Calibri'))]
    _, warnings = make(data, tmp_path)
    assert warnings == [] and (tmp_path / 'export.zip').exists()


@pytest.mark.parametrize('shop', ['photoweb', 'own'])
def test_bleed_at_the_fold(tmp_path, shop):
    data = album(shop)
    data['print'].update(cover='ends', inner=True, bleed=3)
    spreads, last = data['spreads'], str(BOOK['pages'])
    path = photo(tmp_path / 'navy.jpg', (2900, 2100))
    spreads['0']['items'] = [item('photo', asset='navy', x=280, y=0, w=280, h=210)]
    spreads[last]['background']['left'] = '#00ff00'
    spreads['2']['background'].update(left='#ff0000', right='#0000ff')
    spreads['2']['items'] = [item('shape', color='#ffff00', x=200, y=50, w=160, h=50),
                             item('shape', color='#00ffff', x=279.8, y=150, w=50, h=50,
                                  borderWidth=5, borderColor='#ff00ff')]
    spreads['cover']['items'] = [item('shape', color='#ff0000', x=0, y=0, w=280, h=210),
                                 item('shape', color='#0000ff', x=290, y=0, w=280, h=210)]
    made = pages(data, tmp_path, navy=path)

    def color(name, x, y):
        picture = made[name]
        found = picture.getpixel((min(picture.width - 1, round(x * picture.width / 286)),
                                  round((y + 3) * picture.height / 216)))
        return ''.join('01'[v > 128] for v in found)
    assert made['001'].size == (3378, 2551)
    assert made['001'].getpixel((0, 1000)) == pytest.approx((0, 0, 128), abs=6)
    assert color(f'{int(last):03}', 286, 100) == '010'
    assert color('002', 286, 20) == '100' and color('003', 0, 20) == '001'  # each its own colour
    assert color('002', 286, 75) == color('003', 0, 75) == '110'  # what crosses the fold goes on
    assert color('003', 0, 175) == '011'
    assert color('002', 281, 175) == '101'  # the border of the neighbour reaches over the fold ...
    assert color('002', 285, 175) == '100'  # ... but not into the bleed
    assert color('cover-back', 286, 100) == '100' and color('cover-front', 0, 100) == '001'


def test_cover_pages_are_centred(tmp_path):
    data = album('photobox')
    data['spreads']['cover']['items'] = [
        item('shape', color='#000000', x=290 + 90, y=50, w=100, h=100),
        item('shape', color='#000000', x=90, y=50, w=100, h=100)]
    made = pages(data, tmp_path)
    for name in ('cover-front', 'cover-back'):
        left, _, right, _ = made[name].convert('L').point(lambda v: 255 * (v < 128)).getbbox()
        bleed = made[name].width - (left + right)
        assert abs(bleed) <= data['print']['bleed'] * 300 / 25.4 + 2


def test_pixels_keep_their_colours():
    surface = pdf_writer._pixels(Image.new('RGBA', (2, 2), (200, 100, 50, 128)))
    assert bytes(surface.get_data())[:4] == pytest.approx(bytes((25, 50, 100, 128)), abs=1)


def test_says_when_a_page_is_too_large(tmp_path, monkeypatch):
    monkeypatch.setitem(SHOPS['photoweb'], 'limit', .0001)
    sheets, _ = make(album('photoweb'), tmp_path)
    assert len(sheets.notes) == 1 and '001' in sheets.notes[0] and 'accepts' in sheets.notes[0]


@pytest.mark.parametrize('shop', ['flexilivre', 'saal', 'whitewall', 'blurb', 'own'])
def test_print_boxes(tmp_path, shop):
    data = album(shop, **({'inner': True, 'cover': 'ends'} if shop == 'own' else {}))
    data['spreads']['2']['items'] = [item('text', text='Rome')]
    make(data, tmp_path)
    for path in tmp_path.glob('export*.pdf'):
        made, bleed = path.read_bytes(), data['print'][
            'coverBleed' if 'cover' in path.name else 'bleed']
        # Every table tells where its objects are, and points to the table before it.
        at, tables = int(re.search(rb'startxref\n(\d+)\n%%EOF\n$', made)[1]), 0
        while at is not None:
            table, end = made[at:], made.index(b'%%EOF', at)
            assert table.startswith(b'xref\n')
            for first, count, rows in re.findall(
                    rb'(?:xref\n)?(\d+) (\d+)\n((?:\d{10} \d{5} [nf] \n)+)', made[at:end]):
                assert len(rows) == 20 * int(count)
                for n, row in enumerate(rows.splitlines()):
                    if b' n' in row:
                        assert made[int(row[:10]):].startswith(b'%d 0 obj' % (int(first) + n))
            before = re.search(rb'/Prev (\d+)', made[at:end])
            at, tables = before and int(before[1]), tables + 1
        assert tables == 2 and b'/OutputIntents' in made
        found = [[[float(v) / pdf_writer.MM for v in box.split()] for box in boxes]
                 for boxes in re.findall(rb'/MediaBox \[(.*?)\]\s+/BleedBox \[(.*?)\]\s+'
                                         rb'/TrimBox \[(.*?)\]', made)]
        assert len(found) == len(sizes(path)) > 0
        for n, (media, whole, trim) in enumerate(found):
            assert media == pytest.approx(whole, abs=.01)
            inner = 0 if shop in ('whitewall', 'blurb') and 'cover' not in path.name else bleed
            right_page = n % 2 == 0
            double = shop == 'saal' or 'cover' in path.name
            left, right = (bleed, bleed) if double else (inner, bleed) if right_page else (bleed, inner)
            if shop == 'own':  # the front of the cover comes first and the back last
                left = right = bleed
            assert trim == pytest.approx([left, bleed, media[2] - right, media[3] - bleed], abs=.01)
    if shutil.which('pdfinfo'):
        told = subprocess.run(['pdfinfo', '-box', str(tmp_path / 'export.pdf')], text=True,
                              capture_output=True, check=True)
        assert 'TrimBox' in told.stdout and not told.stderr
