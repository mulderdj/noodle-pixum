"""Turn an editor project plus downloaded photos into pages, as .mcfx, PDF or JPEG."""
import hashlib
import json
import os
import re
from pathlib import Path

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

import adjust

register_heif_opener()
Image.MAX_IMAGE_PIXELS = 300_000_000
LOW_DPI = 150
PAGE_BLEED, COVER_BLEED = 3, 10  # mm past the edge, as in Fotowelt's own files
PLAIN = 'plain'
ADJUST_CODE = Path(adjust.__file__).read_bytes()


def workers():
    """Photos to process at the same time: one per core, as far as the free memory allows."""
    try:
        cores = len(os.sched_getaffinity(0))
    except AttributeError:  # not on Linux
        cores = os.cpu_count() or 1
    free = 1e9
    try:
        free = 1024 * int(re.search(r'MemAvailable:\s+(\d+)', Path('/proc/meminfo').read_text())[1])
        group = Path('/sys/fs/cgroup')  # the container's own limit, if it has one
        limit = (group / 'memory.max').read_text().strip()
        if limit != 'max':
            files = re.search(r'^inactive_file (\d+)', (group / 'memory.stat').read_text(), re.M)
            used = int((group / 'memory.current').read_text()) - int(files[1])
            free = min(free, int(limit) - used)
    except (OSError, TypeError, ValueError):
        pass
    return max(1, min(cores, 8, int(free // 400e6)))


def printable(source, target_dir, stem, check=True):
    """Return a JPEG/PNG with upright pixels; untouched when it already is one.

    `check` reads an untouched picture to the end, so that a damaged one raises an error.
    """
    with Image.open(source) as image:
        kind, upright = image.format, image.getexif().get(274, 1) == 1
        if kind in ('JPEG', 'PNG') and upright:
            if check:
                image.draft(None, (image.width // 8, image.height // 8))  # quicker for a JPEG
                image.load()
            target = target_dir / f'{stem}.{"jpg" if kind == "JPEG" else "png"}'
            Path(source).replace(target)
            return target
        profile = image.info.get('icc_profile')
        fixed = ImageOps.exif_transpose(image)
        if fixed.has_transparency_data:
            target = target_dir / f'{stem}.png'
            fixed.convert('RGBA').save(target, icc_profile=profile)
            return target
        target = target_dir / f'{stem}.jpg'
        fixed.convert('RGB').save(target, quality=95, subsampling=0, icc_profile=profile)
        return target


def recipe(change):
    """A name for an adjustment; it also changes when the sums behind it do."""
    if not change:
        return PLAIN
    return hashlib.sha256(json.dumps(change, sort_keys=True).encode() + ADJUST_CODE).hexdigest()[:12]


def _change(use, project, artwork):
    return adjust.combine(use.get('adjust'),
                          None if use['asset'] in artwork else project.get('adjust'))


def wanted(project, artwork=()):
    """Every picture the book needs: {asset id: {recipe: adjustment or None}}."""
    found = {}
    for _, use, name in uses(project, artwork):
        found.setdefault(use['asset'], {})[name] = _change(use, project, artwork)
    return found


def uses(project, artwork=()):
    """Every place where a picture is used: (page, item or background, recipe)."""
    for key, spread in project['spreads'].items():
        for use in [*spread['items'], *spread['background'].get('images', {}).values()]:
            if use.get('asset'):
                yield key, use, recipe(_change(use, project, artwork))


def kept(prints, stem, recipes):
    """Finished pictures of an earlier export, if all of them are there."""
    found = {r: next((p for p in (prints / f'{stem}-{r}.jpg', prints / f'{stem}-{r}.png')
                      if p.exists()), None) for r in recipes}
    return found if all(found.values()) else None


def finish(source, changes, work, prints, stem):
    """Make every wanted version of one downloaded photo; return {recipe: file}."""
    made, ready = {}, printable(source, work, stem, check=PLAIN in changes)
    for name, change in changes.items():
        if change:
            made[name] = adjust.apply(ready, change, work / f'{stem}-{name}')
    if PLAIN in changes:
        made[PLAIN] = ready
    else:
        ready.unlink()
    # Moved only when complete, so that a stopped export leaves no half pictures.
    return {name: path.replace(prints / f'{stem}-{name}{path.suffix}')
            for name, path in made.items()}


def swatch(folder, color, width, height):
    """A plain-colour JPEG at 200 dpi: shapes and page colours need no Pixum artwork."""
    size = tuple(max(50, round(v / 25.4 * 200)) for v in (width, height))
    path = folder / f'colour_{color[1:].lower()}_{size[0]}x{size[1]}.jpg'
    if not path.exists():
        Image.new('RGB', size, color).save(path, quality=95)
    return path


def _look(item):
    return {'border': (item['borderWidth'], item['borderColor']), 'radius': item['radius'],
            'opacity': item['opacity'], 'shadow': item['shadow']}


def decorate(source, changes, work, prints, stem):
    """Like `finish`, for artwork: its plain version is the stored file itself."""
    if not source:
        return {}
    made = {PLAIN: Path(source)} if PLAIN in changes else {}
    for name, change in changes.items():
        if change:
            found = kept(prints, stem, [name])
            if not found:
                path = adjust.apply(source, change, work / f'{stem}-{name}')
                found = {name: path.replace(prints / f'{stem}-{name}{path.suffix}')}
            made.update(found)
    return made


def _bled(box, sheet, bleed):
    """Let a box that lies on the edge of the sheet run on past it, where the printer cuts.

    static/app.js shows the same.
    """
    x, y, width, height = box
    sides = []
    for start, end, size in ((x, x + width, sheet[0]), (y, y + height, sheet[1])):
        sides.append((-bleed if -bleed <= start <= .5 else start,
                      size + bleed if size - .5 <= end <= size + bleed else end))
    (left, right), (top, bottom) = sides
    return left, top, right - left, bottom - top


def build(album, project, prints, folder, output, artwork=(), bleeds=(PAGE_BLEED, COVER_BLEED)):
    """Fill and save `album`, a mcfx_writer.Album or pdf_writer.Sheets.

    `prints` maps (asset id, recipe) -> file; `artwork` holds the ids that are not photos.

    Returns a list of warnings.
    """
    names = {p['id']: p['name'] for p in project.get('photos', []) if p.get('name')}

    def pick(use):
        change = _change(use, project, artwork)
        return prints.get((use['asset'], recipe(change))), change

    def named(use):
        return f' “{names[use["asset"]]}”' if use['asset'] in names else ''

    warnings = []

    def warn(text, item=None, known=False):
        """`known`: the editor has already shown this in its check before the export."""
        warnings.append({'text': f'{label}: {text}', 'page': key, 'item': item, 'known': known})
    page_width, page_height = album.page_size(1)
    cover_width, cover_height = album.page_size('cover')
    for key, spread in project['spreads'].items():
        cover = key == 'cover'
        page = 'cover' if cover else f'spread:{key}'
        label = 'Cover' if cover else ('Page 1' if key == '0' else f'Pages {key}-{int(key) + 1}')
        bleed = bleeds[cover]
        sheet = (cover_width, cover_height) if cover else (2 * page_width, page_height)
        z = 100
        halves = [('left', 0, cover_width, cover_height)] if cover else [
            ('left', 0, page_width, page_height), ('right', page_width, page_width, page_height)]
        for side, x, width, height in halves:
            color = spread['background'].get(side)
            if color:
                box = _bled((x, 0, width, height), sheet, bleed)
                album.add_photo(page, swatch(folder, color, *box[2:]), *box, z=z)
                z += 1
        images = spread['background'].get('images', {})
        places = {side: box for side, *box in halves}
        places['both'] = (0, cover_width, cover_height) if cover \
            else (0, 2 * page_width, page_height)
        for side, image in images.items():
            if side not in places:
                continue
            path, change = pick(image)
            if not path:
                warn(f'the background image{named(image)} is missing')
                continue
            x, width, height = places[side]
            dpi = album.add_photo(page, path, *_bled((x, 0, width, height), sheet, bleed),
                                  enhance=not change,
                                  focus=(image['fx'], image['fy']), zoom=image['zoom'],
                                  opacity=image['opacity'], z=z)
            z += 1
            if dpi < LOW_DPI:
                warn(f'the background prints at only {dpi:.0f} dpi', known=True)
        items = spread['items']
        # Fotowelt itself numbers texts from 7000; do so too unless one lies under a photo.
        top_texts = len(items)
        while top_texts and items[top_texts - 1]['type'] == 'text':
            top_texts -= 1
        for index, item in enumerate(items):
            order = 7000 + index if index >= top_texts else z + index
            box = (item['x'], item['y'], item['w'], item['h'])
            rotation = item['r'] % 360
            if item['type'] != 'text' and not rotation and not item['radius']:
                box = _bled(box, sheet, bleed)
            if item['type'] == 'text':
                if item['text'].strip():
                    if album.add_text(page, item['text'], *box, font=item['font'],
                                      size=item['size'], color=item['color'],
                                      align=item['align'], valign=item['valign'],
                                      bold=item['bold'], italic=item['italic'],
                                      rotation=rotation, z=order):
                        warn(f'the text “{item["text"].strip()[:30]}” has characters that '
                             'cannot be printed', item['id'])
            elif item['type'] == 'shape':
                album.add_photo(page, swatch(folder, item['color'], *box[2:]),
                                *box, rotation=rotation, z=order, **_look(item))
            elif not item['asset']:
                warn('an empty photo frame was left out', item['id'], known=True)
            elif not pick(item)[0]:
                warn(f'the photo{named(item)} could not be downloaded or is damaged, so it is '
                     'missing', item['id'])
            else:
                path, change = pick(item)
                dpi = album.add_photo(page, path, *box, enhance=not change,
                                      focus=(item['fx'], item['fy']), zoom=item['zoom'],
                                      rotation=rotation, z=order, **_look(item))
                if dpi < LOW_DPI:
                    warn(f'the photo{named(item)} prints at only {dpi:.0f} dpi', item['id'],
                         known=True)
    album.save(output)
    return warnings
