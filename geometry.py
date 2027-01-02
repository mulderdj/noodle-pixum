"""Where things are on a sheet, in mm. static/geometry.js has the same rules for the editor."""
from math import cos, radians, sin

FLUSH = .5  # this close to an edge counts as on it


def cover_zones(book):
    """The back, the spine and the front of a cover, from left to right, each as (start, end)."""
    width = min(book['width'], book['coverWidth'] / 2)
    return (0, width), (width, book['coverWidth'] - width), \
        (book['coverWidth'] - width, book['coverWidth'])


def bled_box(box, sheet, bleed):
    """Let a box that lies on the edge of the sheet run on past it, where the printer cuts."""
    x, y, width, height = box
    sides = []
    for start, end, size in ((x, x + width, sheet[0]), (y, y + height, sheet[1])):
        sides.append((-bleed if -bleed <= start <= FLUSH else start,
                      size + bleed if size - FLUSH <= end <= size + bleed else end))
    (left, right), (top, bottom) = sides
    return left, top, right - left, bottom - top


def bounds(box, turn):
    """The leftmost and rightmost point of a turned box."""
    x, _, width, height = box
    half = (abs(cos(radians(turn))) * width + abs(sin(radians(turn))) * height) / 2
    return x + width / 2 - half, x + width / 2 + half


def inner_bleed(box, turn, left, fold, inner):
    """One page printed by itself, with bleed at the fold too: what does a box do there?

    `left` says on which side of the fold the page is. Returns the box, longer if it ends at the
    fold, and whether it belongs to the other page and so has no place in this bleed. A box that
    crosses the fold just goes on.
    """
    x, y, width, height = box
    start, end = bounds(box, turn)
    if start >= fold - FLUSH if left else end <= fold + FLUSH:
        return box, True
    if turn % 360 == 0 and abs((end if left else start) - fold) <= FLUSH:
        if left:
            return (x, y, fold + inner - x, height), False
        return (fold - inner, y, x + width - fold + inner, height), False
    return box, False
