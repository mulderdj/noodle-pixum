"""Turn an editor project plus downloaded photos into an .mcfx file."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener

import adjust
from mcfx_writer import Album

register_heif_opener()
Image.MAX_IMAGE_PIXELS = 300_000_000
LOW_DPI = 150


def printable(source, target_dir, stem):
    """Return a JPEG/PNG with upright pixels; untouched when it already is one."""
    with Image.open(source) as image:
        kind, upright = image.format, image.getexif().get(274, 1) == 1
        if kind in ('JPEG', 'PNG') and upright:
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


def _prints(project, photos, artwork, folder):
    """Make adjusted copies. Returns a function giving the file and its adjustment (or None)."""
    def wanted(use):
        whole_book = None if use['asset'] in artwork else project.get('adjust')
        return adjust.combine(use.get('adjust'), whole_book)

    jobs = {}
    for spread in project['spreads'].values():
        for use in [*spread['items'], *spread['background'].get('images', {}).values()]:
            change = wanted(use) if use.get('asset') in photos else None
            if change:
                jobs[use['asset'], tuple(change.values())] = change
    with ThreadPoolExecutor(2) as pool:  # two full-size photos in memory at a time
        made = dict(zip(jobs, pool.map(
            lambda job: adjust.apply(photos[job[1][0][0]], job[1][1],
                                     folder / f'{job[1][0][0]}_adjusted{job[0]}'),
            enumerate(jobs.items()))))

    def pick(use):
        change = wanted(use)
        if not change:
            return photos[use['asset']], None
        return made[use['asset'], tuple(change.values())], change
    return pick


def build(template, project, photos, folder, output, artwork=()):
    """`photos` maps asset id -> printable file; `artwork` holds the ids that are not photos.

    Returns a list of warnings.
    """
    pick = _prints(project, photos, artwork, folder)
    album = Album(template)
    warnings = []
    page_width, page_height = album.page_size(1)
    cover_width, cover_height = album.page_size('cover')
    for key, spread in project['spreads'].items():
        cover = key == 'cover'
        page = 'cover' if cover else f'spread:{key}'
        label = 'Cover' if cover else ('Page 1' if key == '0' else f'Pages {key}-{int(key) + 1}')
        z = 100
        halves = [('left', 0, cover_width, cover_height)] if cover else [
            ('left', 0, page_width, page_height), ('right', page_width, page_width, page_height)]
        for side, x, width, height in halves:
            color = spread['background'].get(side)
            if color:
                album.add_photo(page, swatch(folder, color, width, height),
                                x, 0, width, height, z=z)
                z += 1
        images = spread['background'].get('images', {})
        places = {side: box for side, *box in halves}
        places['both'] = (0, cover_width, cover_height) if cover \
            else (0, 2 * page_width, page_height)
        for side, image in images.items():
            if side not in places:
                continue
            if image['asset'] not in photos:
                warnings.append(f'{label}: a background image is missing')
                continue
            x, width, height = places[side]
            path, change = pick(image)
            dpi = album.add_photo(page, path, x, 0, width, height, enhance=not change,
                                  focus=(image['fx'], image['fy']), zoom=image['zoom'],
                                  opacity=image['opacity'], z=z)
            z += 1
            if dpi < LOW_DPI:
                warnings.append(f'{label}: the background prints at only {dpi:.0f} dpi')
        items = spread['items']
        # Fotowelt itself numbers texts from 7000; do so too unless one lies under a photo.
        top_texts = len(items)
        while top_texts and items[top_texts - 1]['type'] == 'text':
            top_texts -= 1
        for index, item in enumerate(items):
            order = 7000 + index if index >= top_texts else z + index
            box = (item['x'], item['y'], item['w'], item['h'])
            rotation = item['r'] % 360
            if item['type'] == 'text':
                if item['text'].strip():
                    album.add_text(page, item['text'], *box, font=item['font'],
                                   size=item['size'], color=item['color'], align=item['align'],
                                   valign=item['valign'], bold=item['bold'],
                                   italic=item['italic'], rotation=rotation, z=order)
            elif item['type'] == 'shape':
                album.add_photo(page, swatch(folder, item['color'], item['w'], item['h']),
                                *box, rotation=rotation, z=order, **_look(item))
            elif not item['asset']:
                warnings.append(f'{label}: an empty photo frame was left out')
            elif item['asset'] not in photos:
                warnings.append(f'{label}: a photo could not be downloaded and is missing')
            else:
                path, change = pick(item)
                dpi = album.add_photo(page, path, *box, enhance=not change,
                                      focus=(item['fx'], item['fy']), zoom=item['zoom'],
                                      rotation=rotation, z=order, **_look(item))
                if dpi < LOW_DPI:
                    warnings.append(f'{label}: a photo prints at only {dpi:.0f} dpi')
    album.save(output)
    return warnings
