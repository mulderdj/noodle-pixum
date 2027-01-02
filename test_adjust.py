import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageCms

import adjust
import exporter

MIX = {'exposure': 35, 'contrast': -40, 'shadows': 60, 'highlights': -80, 'warmth': 25,
       'saturation': -30, 'sharpness': 20, 'bw': False}


def only(**values):
    return adjust.combine(values)


def test_combine_adds_and_limits():
    assert adjust.combine(None, {'exposure': 0}) is None
    both = adjust.combine({'exposure': 80, 'bw': True}, {'exposure': 50, 'contrast': -5})
    assert (both['exposure'], both['contrast'], both['bw']) == (100, -5, True)


@pytest.mark.parametrize('name', ['exposure', 'contrast', 'shadows', 'highlights', 'warmth'])
@pytest.mark.parametrize('amount', [-100, -50, 50, 100])
def test_curves_never_reverse_tones(name, amount):
    for curve in adjust.curves(only(**{name: amount})):
        assert all(b >= a - 1e-9 for a, b in zip(curve, curve[1:]))
        assert curve[0] == pytest.approx(0, abs=1e-6)
        if (name, amount > 0) != ('exposure', False):
            assert curve[255] == pytest.approx(1)


@pytest.mark.skipif(not shutil.which('node'), reason='needs node')
def test_preview_uses_the_same_sums(tmp_path):
    shutil.copy(Path(__file__).parent / 'static/adjust.js', tmp_path / 'adjust.mjs')
    script = ("import {curves, matrix, combine} from './adjust.mjs';"
              f'const a = combine({json.dumps(MIX)});'
              'console.log(JSON.stringify([curves(a), matrix(a)]))')
    (tmp_path / 'run.mjs').write_text(script)
    curves, matrix = json.loads(subprocess.check_output(['node', str(tmp_path / 'run.mjs')]))
    for ours, theirs in zip([*adjust.curves(MIX), *adjust.matrix(MIX)], [*curves, *matrix]):
        assert ours == pytest.approx(theirs, abs=1e-9)


@pytest.mark.parametrize('mode,ending', [('RGB', '.jpg'), ('L', '.jpg'), ('CMYK', '.jpg'),
                                         ('RGBA', '.png'), ('P', '.jpg')])
def test_apply_to_every_kind_of_picture(tmp_path, mode, ending):
    source = tmp_path / ('in.jpg' if mode == 'CMYK' else 'in.png')
    Image.new('RGB', (64, 48), '#666666').convert(mode).save(source)
    path = adjust.apply(source, only(exposure=50), tmp_path / 'id_adjusted0')
    assert path.name == 'id_adjusted0' + ending
    with Image.open(path) as image:
        assert image.size == (64, 48) and image.getpixel((5, 5))[0] > 110


def test_black_and_white_and_alpha(tmp_path):
    Image.new('RGBA', (20, 20), (200, 30, 90, 77)).save(tmp_path / 'in.png')
    path = adjust.apply(tmp_path / 'in.png', only(bw=True), tmp_path / 'out')
    r, g, b, a = Image.open(path).getpixel((3, 3))
    assert r == g == b and a == 77


def test_keeps_colours_of_a_profile(tmp_path):
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile('sRGB')).tobytes()
    Image.new('RGB', (20, 20), (200, 30, 90)).save(tmp_path / 'in.png', icc_profile=profile)
    path = adjust.apply(tmp_path / 'in.png', only(sharpness=50), tmp_path / 'out')
    assert all(abs(a - b) < 4 for a, b in zip(Image.open(path).getpixel((9, 9)), (200, 30, 90)))


def test_highlights_save_what_strong_colours_would_burn(tmp_path):
    Image.new('RGB', (20, 20), (240, 200, 190)).save(tmp_path / 'in.png')
    change = only(saturation=100, highlights=-100, exposure=-40)
    with Image.open(adjust.apply(tmp_path / 'in.png', change, tmp_path / 'out')) as image:
        assert 150 < image.getpixel((5, 5))[0] < 250
    picture = (tmp_path / 'in.png').read_bytes()
    assert adjust.lost(picture, only(saturation=100)) == [0, 0, 1]
    assert adjust.lost(picture, change) == [0, 0, 0]
    assert adjust.lost(picture, only(exposure=100, highlights=100))[0] == 1


def icc(space):
    """A small profile: `createProfile` only makes sRGB, LAB and XYZ."""
    def s15(v):
        return round(v * 65536).to_bytes(4, 'big', signed=True)

    def xyz(*v):
        return b'XYZ \0\0\0\0' + b''.join(map(s15, v))

    def gamma(v):
        return b'curv\0\0\0\0\0\0\0\x01' + round(v * 256).to_bytes(2, 'big') + b'\0\0'
    name = b'Linear sRGB' if space == 'linear' else space.encode()
    text = b'desc\0\0\0\0' + (len(name) + 1).to_bytes(4, 'big') + name + b'\0' + bytes(78)
    text += bytes(-len(text) % 4)
    tags = {b'desc': text, b'wtpt': xyz(.9642, 1, .8249), b'cprt': b'text\0\0\0\0x\0\0\0'}
    if space == 'grey':
        tags[b'kTRC'] = gamma(1)
    else:  # the primaries of Display P3 and of sRGB
        colors = ((.5151, .2412, -.0011), (.2920, .6922, .0419), (.1571, .0666, .7841)) \
            if space == 'p3' else ((.4361, .2225, .0139), (.3851, .7169, .0971), (.1431, .0606, .7141))
        for letter, color in zip('rgb', colors):
            tags[f'{letter}XYZ'.encode()] = xyz(*color)
            tags[f'{letter}TRC'.encode()] = gamma(1 if space == 'linear' else 2.2)
    at, table, body = 128 + 4 + 12 * len(tags), b'', b''
    for tag, data in tags.items():
        table += tag + (at + len(body)).to_bytes(4, 'big') + len(data).to_bytes(4, 'big')
        body += data
    head = ((at + len(body)).to_bytes(4, 'big') + bytes(4) + b'\x02\x10\0\0mntr'
            + (b'GRAY' if space == 'grey' else b'RGB ') + b'XYZ ' + bytes(12) + b'acsp' + bytes(28)
            + b''.join(map(s15, (.9642, 1, .8249))) + bytes(48))
    return head + len(tags).to_bytes(4, 'big') + table + body


@pytest.mark.parametrize('space, mode, color, wanted', [
    ('p3', 'RGB', (200, 100, 100), (213, 95, 96)), ('linear', 'RGB', (55, 55, 55), (128, 128, 128)),
    ('grey', 'L', 55, (128, 128, 128)), ('grey', 'LA', (55, 99), (128, 128, 128, 99))])
def test_other_colour_profiles(tmp_path, space, mode, color, wanted):
    source = tmp_path / 'in.png'
    Image.new(mode, (40, 40), color).save(source, icc_profile=icc(space))
    with Image.open(source) as image:
        assert adjust.foreign(image)
        assert adjust.srgb(image).getpixel((5, 5)) == pytest.approx(wanted, abs=4)
    with Image.open(exporter.printable(source, tmp_path, 'out')) as image:
        assert image.getpixel((5, 5)) == pytest.approx(wanted, abs=4)
        assert not adjust.foreign(image) and image.info['icc_profile'] == adjust.SRGB_BYTES


def test_cmyk_becomes_rgb_and_srgb_stays_as_it_is(tmp_path):
    Image.new('CMYK', (40, 40), (0, 255, 255, 0)).save(tmp_path / 'in.jpg', icc_profile=icc('p3'))
    with Image.open(exporter.printable(tmp_path / 'in.jpg', tmp_path, 'out')) as image:
        assert image.mode == 'RGB' and image.getpixel((5, 5))[0] > 200 > 60 > image.getpixel((5, 5))[1]
        assert image.info['icc_profile'] == adjust.SRGB_BYTES
    Image.new('RGB', (40, 40), 'navy').save(tmp_path / 'in.jpg', icc_profile=adjust.SRGB_BYTES)
    data = (tmp_path / 'in.jpg').read_bytes()
    assert exporter.printable(tmp_path / 'in.jpg', tmp_path, 'same').read_bytes() == data
