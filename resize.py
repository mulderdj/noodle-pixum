"""Fit a finished design to another book: other page size, page count or cover."""
import copy
from math import cos, hypot, radians, sin

from geometry import bounds, cover_zones


def _across_cover(old, new):
    """Where a place on the old cover ends up on the new one: the back, the spine and the front
    each get their own scale, so that nothing moves onto the spine when its width changes."""
    (_, a), (_, b), (_, c) = cover_zones(old)
    (_, d), (_, e), (_, f) = cover_zones(new)

    def place(x):
        if x <= a:
            return x * d / a
        return d + (x - a) * (e - d) / (b - a) if x < b else e + (x - b) * (f - e) / (c - b)
    return place


def _fit_item(item, sx, sy, page_width, page_height, is_art, exact=False, place=None):
    """Scale one item in place; `page_width` and `page_height` are the old ones."""
    across, down = (item['x'] + item['w'] / 2) * sx, item['y'] + item['h'] / 2
    if place:
        left, right = bounds([item[n] for n in 'xywh'], item['r'])
        across = (place(left) + place(right)) / 2
        sx = max(.1, (place(right) - place(left)) / (right - left))  # a new book can have no spine
    both = min(sx, sy)
    spans = item['w'] >= .95 * page_width or item['h'] >= .95 * page_height
    if is_art and not spans:
        wider = taller = both  # clipart keeps its shape; a photo is cropped to its new frame
    else:
        turn = radians(item['r'])
        wider = hypot(cos(turn) * sx, sin(turn) * sy)
        taller = hypot(sin(turn) * sx, cos(turn) * sy)
    item['w'], item['h'] = max(1, item['w'] * wider), max(1, item['h'] * taller)
    item['x'], item['y'] = across - item['w'] / 2, down * sy - item['h'] / 2
    for name in ('x', 'y', 'w', 'h'):
        item[name] = round(item[name], 2)
    if item['type'] == 'text':
        item['size'] = item['size'] * both if exact else \
            min(400, max(4, round(item['size'] * both)))
    else:
        item['borderWidth'] = round(min(50, item['borderWidth'] * both), 2)
        item['radius'] = round(min(500, item['radius'] * both), 2)


def fit(spreads, old, new, artwork=(), exact=False):
    """Return (spreads for the new book, pages with content that it has no room for).

    `old` and `new` are the books' sizes as stored with an album. `exact` allows text sizes that
    the editor does not have, such as 11.4, so that lines break as they did.
    """
    result, lost = {}, []
    for key in ['cover', *map(str, range(0, new['pages'] + 1, 2))]:
        result[key] = copy.deepcopy(spreads.get(key)) or {
            'background': {'left': None, 'right': None, 'images': {}}, 'items': []}
        result[key]['background'].setdefault('images', {})
    for page in range(new['pages'] + 1, old['pages'] + 1):
        side, key = 'right' if page % 2 else 'left', str(page - page % 2)
        ground = spreads[key]['background']
        images = ground.get('images', {})

        def on_page(item):
            return (item['x'] + item['w'] / 2 >= old['width']) == (side == 'right')
        if ground.get(side) or side in images or 'both' in images \
                or any(on_page(i) for i in spreads[key]['items']):
            lost.append(page)
        if key in result:  # only the right half of the last spread goes
            kept = result[key]
            kept['items'] = [i for i in kept['items'] if not on_page(i)]
            kept['background'][side] = None
            kept['background']['images'].pop(side, None)
            if 'both' in kept['background']['images']:
                kept['background']['images']['left'] = kept['background']['images'].pop('both')
    for key, spread in result.items():
        name = ('coverWidth', 'coverHeight') if key == 'cover' else ('width', 'height')
        sx, sy = (new[n] / old[n] for n in name)
        if (sx, sy) == (1, 1) and (key != 'cover' or old['width'] == new['width']):
            continue
        for item in spread['items']:
            _fit_item(item, sx, sy, old['width'], old[name[1]], item.get('asset') in artwork,
                      exact, _across_cover(old, new) if key == 'cover' else None)
    return result, lost


def helpers(data, old, new):
    """The guides and text styles of an album, scaled along with its pages."""
    guides, styles = copy.deepcopy(data.get('guides')), copy.deepcopy(data.get('styles'))
    for key, width, height in (('pages', 'width', 'height'), ('cover', 'coverWidth', 'coverHeight')):
        for axis, name in (('x', width), ('y', height)) if guides else ():
            place = _across_cover(old, new) if name == 'coverWidth' else \
                lambda v, name=name: v * new[name] / old[name]
            guides[key][axis] = [round(place(v), 2) for v in guides[key][axis]]
    both = min(new['width'] / old['width'], new['height'] / old['height'])
    for style in styles or []:
        style['size'] = min(400, max(4, round(style['size'] * both)))
    return {'guides': guides, 'styles': styles}
