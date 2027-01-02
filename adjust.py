"""Photo adjustments for print. static/adjust.js previews the same sums: keep the two in step."""
import io
from functools import lru_cache

from PIL import Image, ImageChops, ImageCms, ImageFilter

SLIDERS = ('exposure', 'contrast', 'shadows', 'highlights', 'warmth', 'saturation', 'sharpness')
LIGHT = SLIDERS[:5]  # what `curves` does
SRGB = ImageCms.createProfile('sRGB')
SRGB_BYTES = ImageCms.ImageCmsProfile(SRGB).tobytes()


def combine(*parts):
    """Add up adjustments (the photo's own and the whole book's). None when nothing changes."""
    parts = [p for p in parts if p]
    total = {name: max(-100, min(100, sum(p.get(name, 0) for p in parts))) for name in SLIDERS}
    total['bw'] = any(p.get('bw') for p in parts)
    return total if any(total.values()) else None


def _lift(x, amount):
    """Raise (or lower) the dark end, leaving black and white where they are."""
    return x + amount * (2 if amount > 0 else 1) * x * (1 - x) ** 3


def tone(x, a):
    """One brightness level, 0 to 1, before warmth."""
    light = x / 12.92 if x <= .04045 else ((x + .055) / 1.055) ** 2.4
    gain = 2 ** (a['exposure'] / 50)
    light = 1 - (1 - light) ** gain if gain > 1 else light * gain
    x = light * 12.92 if light <= .0031308 else 1.055 * light ** (1 / 2.4) - .055
    x = _lift(x, a['shadows'] / 100)
    x = 1 - _lift(1 - x, -a['highlights'] / 100)
    return x + a['contrast'] / 100 * x * (1 - x) * (2 * x - 1)


def curves(a):
    """Red, green and blue output (0 to 1) for each input level."""
    levels = [min(1, max(0, tone(n / 255, a))) for n in range(256)]
    bend = 2 ** (.35 * a['warmth'] / 100)
    return [v ** (1 / bend) for v in levels], levels, [v ** bend for v in levels]


def matrix(a):
    """How much of red, green and blue goes into each colour."""
    keep = 0 if a['bw'] else 1 + a['saturation'] / 100
    grey = (.213, .715, .072)
    return [[(1 - keep) * g + (keep if row == col else 0) for col, g in enumerate(grey)]
            for row in range(3)]


@lru_cache(64)
def _differs(data):
    """Does this colour profile give other colours than sRGB? Its name does not tell."""
    try:
        profile = ImageCms.ImageCmsProfile(io.BytesIO(data))
        if profile.profile.xcolor_space.strip() != 'RGB':
            return True
        levels = range(0, 256, 51)
        colors = Image.new('RGB', (36, 6))
        colors.putdata([(r, g, b) for r in levels for g in levels for b in levels])
        shown = ImageCms.profileToProfile(colors, profile, SRGB)
    except (ImageCms.PyCMSError, OSError, ValueError, TypeError):
        return False  # broken: use the colours as they are
    return max(high for _, high in ImageChops.difference(colors, shown).getextrema()) > 3


def foreign(image):
    """Would this picture look wrong as plain sRGB?"""
    profile = image.info.get('icc_profile')
    return image.mode in ('CMYK', 'LAB') or bool(profile) and _differs(profile)


def srgb(image):
    """The picture in the colours of a screen: RGB, or RGBA if it is see-through."""
    alpha = image.convert('RGBA').getchannel('A') if image.has_transparency_data else None
    profile = image.info.get('icc_profile') if foreign(image) else None
    if image.mode.startswith('I'):
        image = image.convert('I').point(lambda v: v / 256).convert('L')
    if image.mode in ('1', 'L', 'LA', 'La'):
        image = image.convert('L')
    elif image.mode not in ('CMYK', 'LAB'):
        image = image.convert('RGB')
    if profile:
        try:
            image = ImageCms.profileToProfile(image, ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                                              SRGB, outputMode='RGB')
        except (ImageCms.PyCMSError, OSError, ValueError, TypeError):
            pass  # a mismatched profile: use the colours as they are
    image = image.convert('RGB')
    image.info.pop('icc_profile', None)
    if alpha:
        image.putalpha(alpha)
    return image


def lost(picture, a):
    """How much of a small picture (bytes) becomes plain white, plain black, or loses the detail of
    one of its colours by adjusting it."""
    with Image.open(io.BytesIO(picture)) as image:
        before = srgb(image).convert('RGB')
    after = _adjusted(before, a)
    total = before.width * before.height

    def part(result):
        red, green, blue = result.split()
        least, most = (pick(pick(red, green), blue).histogram()
                       for pick in (ImageChops.darker, ImageChops.lighter))
        white = sum(least[251:])
        return white / total, sum(most[:5]) / total, (sum(most[251:]) - white) / total
    return [max(0, round(y - x, 3)) for x, y in zip(part(before), part(after))]


def _adjusted(result, a):
    """Change the light and colours of an sRGB picture."""
    steps = [a]
    if a['bw'] or a['saturation']:
        # First the light: stronger colours could be too bright for highlights to save.
        steps = [{**a, 'warmth': 0}, {**dict.fromkeys(SLIDERS, 0), 'warmth': a['warmth']}]
    for n, step in enumerate(steps):
        if n:
            result = result.convert('RGB', [v for row in matrix(a) for v in (*row, 0)])
        if any(step[name] for name in LIGHT):
            result = result.point([round(v * 255) for curve in curves(step) for v in curve])
    return result


def apply(source, a, target):
    """Write an adjusted copy of a JPEG/PNG as `target` plus the right ending; return its path."""
    with Image.open(source) as image:
        result = srgb(image)
    alpha = result.getchannel('A') if result.mode == 'RGBA' else None
    result = _adjusted(result.convert('RGB'), a)
    if a['sharpness'] > 0:
        # The radius follows the photo's size, so that the preview can show the same.
        result = result.filter(ImageFilter.UnsharpMask(
            max(result.size) / 1600, round(a['sharpness'] * 1.5), 0))
    if alpha:
        result.putalpha(alpha)
        path = target.with_suffix('.png')
        result.save(path, icc_profile=SRGB_BYTES)
    else:
        path = target.with_suffix('.jpg')
        result.save(path, quality=95, subsampling=0, icc_profile=SRGB_BYTES)
    return path
