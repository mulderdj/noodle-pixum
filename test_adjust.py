import json
import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image, ImageCms

import adjust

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
