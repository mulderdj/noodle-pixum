"""Photo adjustments for print. static/adjust.js previews the same sums: keep the two in step."""
import io

from PIL import Image, ImageChops, ImageCms, ImageFilter

SLIDERS = ('exposure', 'contrast', 'shadows', 'highlights', 'warmth', 'saturation', 'sharpness')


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


def _srgb(image):
    """Screens show sRGB, so work in it; also turns CMYK and grey pictures into RGB."""
    profile = image.info.get('icc_profile')
    if image.mode.startswith('I'):
        image = image.convert('I').point(lambda v: v / 256).convert('L')
    if image.mode in ('P', '1', 'LA', 'RGBA', 'PA'):
        image = image.convert('RGB')
    if profile:
        try:
            return ImageCms.profileToProfile(image, ImageCms.ImageCmsProfile(io.BytesIO(profile)),
                                             ImageCms.createProfile('sRGB'), outputMode='RGB')
        except (ImageCms.PyCMSError, OSError, ValueError):
            pass  # a broken or mismatched profile: use the colours as they are
    return image.convert('RGB')


def lost(picture, a):
    """How much of a small picture (bytes) becomes plain white and plain black by adjusting it."""
    with Image.open(io.BytesIO(picture)) as image:
        before = _srgb(image)
    after = _adjusted(before, a)
    total = before.width * before.height

    def part(result, pick, levels):
        red, green, blue = result.split()
        return sum(pick(pick(red, green), blue).histogram()[levels]) / total
    return [max(0, round(part(after, pick, levels) - part(before, pick, levels), 3)) for pick, levels in
            ((ImageChops.darker, slice(251, 256)), (ImageChops.lighter, slice(0, 5)))]


def _adjusted(result, a):
    """Change the light and colours of an sRGB picture."""
    if a['bw'] or a['saturation']:
        result = result.convert('RGB', [v for row in matrix(a) for v in (*row, 0)])
    return result.point([round(v * 255) for curve in curves(a) for v in curve])


def apply(source, a, target):
    """Write an adjusted copy of a JPEG/PNG as `target` plus the right ending; return its path."""
    with Image.open(source) as image:
        alpha = image.convert('RGBA').getchannel('A') if image.has_transparency_data else None
        result = _adjusted(_srgb(image), a)
    if a['sharpness'] > 0:
        # The radius follows the photo's size, so that the preview can show the same.
        result = result.filter(ImageFilter.UnsharpMask(
            max(result.size) / 1600, round(a['sharpness'] * 1.5), 0))
    if alpha:
        result.putalpha(alpha)
        path = target.with_suffix('.png')
        result.save(path)
    else:
        path = target.with_suffix('.jpg')
        result.save(path, quality=95, subsampling=0)
    return path
