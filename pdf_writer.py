"""Draw a finished design as a PDF, or as one JPEG per page.

`Sheets` takes the same calls as mcfx_writer.Album, so exporter.build can fill either one.
JPEG photos go into a PDF as they are. Text is set by Pango in the fonts of
static/fonts/print; static/draw.js shows the same fonts when an album is not for Pixum.
"""
import hashlib
import io
import math
import re
import threading
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

import cairocffi as cairo
from cffi import FFI
from PIL import Image, ImageDraw, ImageFilter, ImageOps

import adjust
import geometry
import pdf_boxes
import resize
from shops import SHOPS

MM = 72 / 25.4  # points
PPI = 300
MAX_PIXELS = 90e6
LINE_HEIGHT = 1.2  # as .item .text in static/style.css
SHADOW, BLUR, SHADE = 1, 1.5, 0x55  # mm, mm, of 255: as in static/draw.js
FONTS = {  # the free fonts that stand in for these, most of them with the same letter widths
    'Arial': 'Liberation Sans', 'Calibri': 'Carlito', 'Cambria': 'Caladea',
    'Comic Sans MS': 'Comic Relief', 'Courier New': 'Liberation Mono', 'Georgia': 'Gelasio',
    'Tahoma': 'DejaVu Sans Condensed', 'Times New Roman': 'Liberation Serif',
    'Trebuchet MS': 'Fira Sans', 'Verdana': 'DejaVu Sans'}
OTHER_FONT = 'Liberation Sans'

ffi = FFI()
ffi.include(cairo.ffi)
ffi.cdef('''
    typedef struct _PangoLayout PangoLayout;
    typedef struct _PangoContext PangoContext;
    typedef struct _PangoFontDescription PangoFontDescription;
    typedef struct _PangoFontMetrics PangoFontMetrics;
    typedef struct _PangoLayoutLine PangoLayoutLine;
    typedef struct { int x, y, width, height; } PangoRectangle;
    void g_object_unref(void *);
    PangoLayout *pango_cairo_create_layout(cairo_t *);
    PangoContext *pango_layout_get_context(PangoLayout *);
    void pango_context_set_round_glyph_positions(PangoContext *, int);
    void pango_cairo_context_set_font_options(PangoContext *, const cairo_font_options_t *);
    PangoFontDescription *pango_font_description_new(void);
    void pango_font_description_free(PangoFontDescription *);
    void pango_font_description_set_family(PangoFontDescription *, const char *);
    void pango_font_description_set_style(PangoFontDescription *, int);
    void pango_font_description_set_weight(PangoFontDescription *, int);
    void pango_font_description_set_absolute_size(PangoFontDescription *, double);
    PangoFontMetrics *pango_context_get_metrics(
        PangoContext *, const PangoFontDescription *, void *);
    int pango_font_metrics_get_ascent(PangoFontMetrics *);
    int pango_font_metrics_get_descent(PangoFontMetrics *);
    void pango_font_metrics_unref(PangoFontMetrics *);
    void pango_layout_set_font_description(PangoLayout *, const PangoFontDescription *);
    void pango_layout_set_auto_dir(PangoLayout *, int);
    void pango_layout_set_width(PangoLayout *, int);
    void pango_layout_set_wrap(PangoLayout *, int);
    void pango_layout_set_text(PangoLayout *, const char *, int);
    int pango_layout_get_line_count(PangoLayout *);
    int pango_layout_get_unknown_glyphs_count(PangoLayout *);
    PangoLayoutLine *pango_layout_get_line_readonly(PangoLayout *, int);
    void pango_layout_line_get_extents(PangoLayoutLine *, PangoRectangle *, PangoRectangle *);
    void pango_cairo_show_layout_line(cairo_t *, PangoLayoutLine *);
    int FcConfigAppFontAddDir(void *, const unsigned char *);
''')
_libraries, _lock = [], threading.RLock()  # Pango is not made for several threads at once


def _pango():
    """The libraries for text, opened at the first use and given the app's own fonts."""
    with _lock:
        if not _libraries:
            pango = ffi.dlopen('libpangocairo-1.0.so.0')
            config = ffi.dlopen('libfontconfig.so.1')
            fonts = Path(__file__).parent / 'static' / 'fonts' / 'print'
            if not config.FcConfigAppFontAddDir(ffi.NULL, str(fonts).encode()):
                raise RuntimeError('The fonts for printing cannot be read')
            _libraries.append(pango)
    return _libraries[0]


class _Text:
    """A text laid out in points. Use it in a `with`, because Pango does not clean up itself."""

    def __init__(self, context, text, width, font, size, bold, italic):
        pango = self.pango = _pango()
        self.context, self.size = context, size
        self.layout = pango.pango_cairo_create_layout(context._pointer)
        self.font = pango.pango_font_description_new()
        settings = pango.pango_layout_get_context(self.layout)
        options = cairo.FontOptions(hint_style=cairo.HINT_STYLE_NONE,
                                    hint_metrics=cairo.HINT_METRICS_OFF,
                                    antialias=cairo.ANTIALIAS_GRAY)
        pango.pango_cairo_context_set_font_options(settings, options._pointer)
        pango.pango_context_set_round_glyph_positions(settings, 0)
        pango.pango_font_description_set_family(
            self.font, FONTS.get(font, OTHER_FONT).encode())
        pango.pango_font_description_set_style(self.font, 2 if italic else 0)
        pango.pango_font_description_set_weight(self.font, 700 if bold else 400)
        pango.pango_font_description_set_absolute_size(self.font, size * 1024)
        metrics = pango.pango_context_get_metrics(settings, self.font, ffi.NULL)
        up, down = (f(metrics) / 1024 for f in (pango.pango_font_metrics_get_ascent,
                                                pango.pango_font_metrics_get_descent))
        pango.pango_font_metrics_unref(metrics)
        self.baseline = (LINE_HEIGHT * size - up - down) / 2 + up
        pango.pango_layout_set_font_description(self.layout, self.font)
        pango.pango_layout_set_auto_dir(self.layout, 0)
        pango.pango_layout_set_width(self.layout, round(width * 1024))
        pango.pango_layout_set_wrap(self.layout, 2)  # between words, or else inside one
        data = text.removesuffix('\n').encode()  # a browser draws no empty line for that one
        pango.pango_layout_set_text(self.layout, data, len(data))
        self.lines = pango.pango_layout_get_line_count(self.layout)
        self.unknown = pango.pango_layout_get_unknown_glyphs_count(self.layout)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.pango.pango_font_description_free(self.font)
        self.pango.g_object_unref(self.layout)

    def draw(self, width, height, align, valign):
        step, box = LINE_HEIGHT * self.size, ffi.new('PangoRectangle *')
        top = (height - self.lines * step) * {'top': 0, 'middle': .5, 'bottom': 1}[valign]
        for n in range(self.lines):
            line = self.pango.pango_layout_get_line_readonly(self.layout, n)
            self.pango.pango_layout_line_get_extents(line, ffi.NULL, box)
            room = width - box.width / 1024
            self.context.move_to(room * {'left': 0, 'center': .5, 'right': 1}[align],
                                 top + n * step + self.baseline)
            self.pango.pango_cairo_show_layout_line(self.context._pointer, line)


def _rounded(context, x, y, width, height, radius):
    if radius <= 0:
        context.rectangle(x, y, width, height)
        return
    context.new_sub_path()
    for n, (cx, cy) in enumerate(((x + width - radius, y + radius),
                                  (x + width - radius, y + height - radius),
                                  (x + radius, y + height - radius), (x + radius, y + radius))):
        context.arc(cx, cy, radius, (n - 1) * math.pi / 2, n * math.pi / 2)
    context.close_path()


def _color(text):
    return tuple(int(text[n:n + 2], 16) / 255 for n in (1, 3, 5))


def _pixels(image):
    """A Pillow image as a cairo surface."""
    data = bytearray(image.convert('RGBA').convert('RGBa').tobytes('raw', 'BGRa'))
    return cairo.ImageSurface.create_for_data(data, cairo.FORMAT_ARGB32, *image.size)


def _shadow(width, height, spread, radius):
    """The blurred shadow of a box, as a surface, with its margin in mm and pixels per mm."""
    dots, margin = 150 / 25.4, spread + 2 * BLUR
    size = [max(1, round((v + 2 * margin) * dots)) for v in (width, height)]
    mask, edge = Image.new('L', size), (margin - spread) * dots
    ImageDraw.Draw(mask).rounded_rectangle(
        (edge, edge, size[0] - edge, size[1] - edge), (radius + spread if radius else 0) * dots,
        fill=SHADE)
    mask = mask.filter(ImageFilter.GaussianBlur(BLUR / 2 * dots))
    black = Image.new('L', size)
    return _pixels(Image.merge('RGBA', (black, black, black, mask))), margin, dots


def _usable(path, folder, factor):
    """The picture as it can go into the file, made smaller if `factor` is under 0.9."""
    with Image.open(path) as image:
        turned = image.getexif().get(274, 1) != 1
        if image.format == 'JPEG' and image.mode in ('RGB', 'L') and not turned \
                and factor >= .9 and not adjust.foreign(image):
            return path
        name = hashlib.sha256(f'{path} {factor:.4f}'.encode()).hexdigest()[:24]
        if factor < .9:
            image.thumbnail([max(1, math.ceil(v * factor)) for v in image.size], Image.LANCZOS)
        if turned:
            image = ImageOps.exif_transpose(image)
        image = adjust.srgb(image)
        clear = image.mode == 'RGBA'
        target = folder / f'{name}.{"png" if clear else "jpg"}'
        if clear:
            image.save(target, compress_level=1)
        else:
            image.save(target, quality=95, subsampling=0)
        return target


def fitted(data, art=()):
    """The album with its pages and cover in the sizes that were chosen for the shop."""
    old, goal = data['book'], data['print']
    new = {**old, 'width': goal['width'], 'height': goal['height'],
           'coverWidth': goal['coverWidth'], 'coverHeight': goal['coverHeight']}
    if goal['cover'] != 'apart':
        spine = min(60, max(0, old['coverWidth'] - 2 * old['width']))
        new.update(coverWidth=2 * goal['width'] + spine, coverHeight=goal['height'])
    spreads, _ = resize.fit(data['spreads'], old, new, art, exact=True)
    if goal['cover'] == 'none':
        del spreads['cover']
    return {**data, 'book': new, 'spreads': spreads}


def plain(data):
    """The album in the sizes of the book itself, with nothing around the pages."""
    return {**data, 'print': {
        'shop': 'own', 'format': 'jpg', 'layout': 'double', 'cover': 'apart', 'inner': False,
        'bleed': 0, 'coverBleed': 0,
        **{k: data['book'][k] for k in ('width', 'height', 'coverWidth', 'coverHeight')}}}


def inspect(data, art):
    """What the editor cannot see itself: the album in the sizes and the fonts of the shop.

    `art` maps ids to the records of artwork. Returns {'texts': texts with characters that cannot
    be printed or that do not fit, 'dpi': how sharp every picture prints}.
    """
    data, texts, sharp = fitted(data, art), [], []
    book, known = data['book'], {**{p['id']: p for p in data['photos']}, **art}
    for key, spread in data['spreads'].items():
        cover = key == 'cover'
        size = (book['coverWidth'], book['coverHeight']) if cover else \
            (2 * book['width'], book['height'])
        bleed = data['print']['coverBleed' if cover and data['print']['cover'] == 'apart'
                              else 'bleed']

        def judge(use, box, **where):
            facts = known.get(use['asset'], {})
            if facts.get('w') and facts.get('h'):
                if not (use.get('r', 0) % 360 or use.get('radius')):
                    box = geometry.bled_box(box, size, bleed)
                sharp.append({'page': key, **where, 'dpi': 25.4 / use['zoom'] * min(
                    facts['w'] / box[2], facts['h'] / box[3])})
        for side, use in spread['background'].get('images', {}).items():
            half = size[0] if cover or side == 'both' else book['width']
            judge(use, (book['width'] if side == 'right' else 0, 0, half, size[1]), side=side)
        for item in spread['items']:
            box = [item[n] for n in 'xywh']
            if item['type'] == 'photo' and item['asset']:
                judge(item, box, item=item['id'])
            elif item['type'] == 'text' and item['text'].strip():
                unknown, full = _measure(item['text'], box[2], box[3], item['font'], item['size'],
                                         item['bold'], item['italic'])
                if unknown or full:
                    texts.append({'page': key, 'item': item['id'], 'unknown': unknown,
                                  'full': full})
    return {'texts': texts, 'dpi': sharp}


def _clean(text):
    return re.sub(r'[\x00-\x08\x0b-\x1f\ufffe\uffff]', '', text)


def _measure(text, width, height, *style):
    """How many characters the font lacks, and whether the text needs more room than its box."""
    with _lock, _Text(cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1)), _clean(text),
                      width * MM, *style) as laid:
        return laid.unknown, laid.lines * LINE_HEIGHT * laid.size > (height + 1) * MM


class View(NamedTuple):
    """One page of the file: a rectangle on a spread, in mm."""
    name: str
    key: str | None  # of the spread; None is a white page
    x: float
    y: float
    width: float
    height: float
    shown: tuple  # from which x to which; the rest is the inside of the cover, which stays white
    left: bool | None = None  # a single page: is it left of the fold?
    fold: float = 0
    inner: float = 0  # bleed at the fold

    def cuts(self):
        """How much the printer cuts off: left, top, right and bottom."""
        bleed = -self.y
        return (self.inner if self.left is False else bleed, bleed,
                self.inner if self.left else bleed, bleed)


class Sheets:
    """The pages of one album, filled by exporter.build and then drawn by `save`."""

    def __init__(self, data, folder, workers=1):
        self.book, self.goal = data['book'], data['print']
        self.rules = SHOPS[self.goal['shop']]
        self.bleeds = self.goal['bleed'], self.goal['coverBleed'] \
            if self.goal['cover'] == 'apart' else self.goal['bleed']
        self.folder, self.workers = folder, workers
        self.content, self.files, self.notes = {}, [], []

    def page_size(self, page=1):
        names = ('coverWidth', 'coverHeight') if page == 'cover' else ('width', 'height')
        return tuple(self.book[n] for n in names)

    def _add(self, page, z, kind, **values):
        self.content.setdefault(page.removeprefix('spread:'), []).append((z, kind, values))

    def add_photo(self, page, path, x, y, width, height, focus=(.5, .5), rotation=0, zoom=1,
                  z=0, enhance=True, border=(0, ''), radius=0, opacity=1, shadow=False):
        with Image.open(path) as image:
            px, py = image.size
            if image.getexif().get(274, 1) >= 5:  # EXIF: stored sideways
                px, py = py, px
        scale = max(width / px, height / py) * max(1, zoom)
        self._add(page, z, 'photo', path=Path(path), box=(x, y, width, height), focus=focus,
                  turn=rotation, full=(px * scale, py * scale), zoom=max(1, zoom), dpi=25.4 / scale, border=border,
                  radius=radius, opacity=opacity, shadow=shadow)
        return 25.4 / scale

    def add_text(self, page, text, x, y, width, height, font='Arial', size=12, color='#000000',
                 align='left', bold=False, rotation=0, italic=False, valign='top', z=0):
        """Returns how many characters the font cannot show."""
        style = (_clean(text), width * MM, font, size, bold, italic)
        self._add(page, z, 'text', box=(x, y, width, height), style=style, color=color,
                  turn=rotation, align=align, valign=valign)
        return _measure(text, width, height, font, size, bold, italic)[0]

    def _views(self):
        """Every page of the file."""
        goal, pages = self.goal, self.book['pages']
        w, h, bleed = goal['width'], goal['height'], goal['bleed']
        inner = bleed if goal['inner'] else 0
        found = []

        def side(name, key, start, left):
            """One page; `left` says whether its outer edge is on the left."""
            x = start - (bleed if left else inner)
            found.append(View(name, key, x, -bleed, w + bleed + inner, h + 2 * bleed,
                              (x, x + w + bleed + inner), left, start + w if left else start,
                              inner))
        front = self.book['coverWidth'] - w
        if goal['cover'] == 'ends':
            side('cover-front', 'cover', front, False)
        if goal['layout'] == 'double':
            for n in range(0, pages + 1, 2):
                name = '-'.join(f'{p:03}' for p in (n, n + 1) if 1 <= p <= pages)
                found.append(View(name, str(n), -bleed, -bleed, 2 * w + 2 * bleed, h + 2 * bleed,
                                  (w if n == 0 else -bleed, 2 * w + bleed if n < pages else w)))
        else:
            for n in range(1, pages + 1):
                side(f'{n:03}', str(n - n % 2), w if n % 2 else 0, not n % 2)
            step = self.rules.get('step', 1)
            wanted = max(self.rules.get('least', 0), math.ceil(pages / step) * step)
            for n in range(pages + 1, wanted + 1):
                side(f'{n:03}', None, 0, not n % 2)
            if wanted > pages:
                self.notes.append(f'{wanted - pages} white pages were added at the end, because '
                                  f'{self.rules["name"]} needs {wanted} pages')
        if goal['cover'] == 'ends':
            side('cover-back', 'cover', 0, True)
        return found

    def _cover(self):
        by, (w, h) = self.goal['coverBleed'], self.page_size('cover')
        return View('cover', 'cover', -by, -by, w + 2 * by, h + 2 * by, (-by, w + by))

    def _prepare(self, ppi):
        """Make the pictures that cannot go in as they are; `ppi` is the finest they may be."""
        finest = {}
        for content in self.content.values():
            for _, kind, values in content:
                if kind == 'photo':
                    path = values['path']
                    finest[path] = min(finest.get(path, 1e9), values['dpi'])
        with ThreadPoolExecutor(self.workers) as pool:
            made = pool.map(lambda path: _usable(path, self.folder, ppi / finest[path]
                                                 if ppi else 1), finest)
            self.pictures = dict(zip(finest, made))

    def _surface(self, path, raster):
        if raster or path.suffix == '.png':
            with Image.open(path) as image:
                return _pixels(image)
        with Image.open(path) as image:
            surface = cairo.ImageSurface(cairo.FORMAT_RGB24, *image.size)
        # Only the size of this surface counts: the JPEG itself goes into the PDF.
        surface.set_mime_data('image/jpeg', path.read_bytes())
        surface.set_mime_data('application/x-cairo.uuid', str(path).encode())
        return surface

    def _draw_photo(self, context, raster, box, path, focus, full, border, radius, opacity,
                    shadow, **_):
        _, _, w, h = box
        thick, radius = border[0], min(radius, w / 2, h / 2)
        together = opacity < 1 and (thick or shadow)
        if together:
            context.push_group()
        if thick or shadow:
            # Neither shows through the picture. The small overlap hides the seam.
            far, lap = 3 * (w + h + thick + 9), min(.05, w / 4, h / 4)
            context.save()
            context.set_fill_rule(cairo.FILL_RULE_EVEN_ODD)
            context.rectangle(-far, -far, 2 * far + w, 2 * far + h)
            _rounded(context, lap, lap, w - 2 * lap, h - 2 * lap, max(0, radius - lap))
            context.clip()
            context.set_fill_rule(cairo.FILL_RULE_WINDING)
            if shadow:
                surface, margin, dots = _shadow(w, h, thick, radius)
                context.save()
                context.translate(SHADOW - margin, SHADOW - margin)
                context.scale(1 / dots, 1 / dots)
                context.set_source_surface(surface)
                context.paint()
                context.restore()
            if thick:
                _rounded(context, -thick, -thick, w + 2 * thick, h + 2 * thick,
                         radius + thick if radius else 0)
                context.set_source_rgb(*_color(border[1]))
                context.fill()
            context.restore()
        surface = self._surface(self.pictures[path], raster)
        context.save()
        _rounded(context, 0, 0, w, h, radius)
        context.clip()
        context.translate((w - full[0]) * focus[0], (h - full[1]) * focus[1])
        context.scale(full[0] / surface.get_width(), full[1] / surface.get_height())
        context.set_source_surface(surface)
        if raster:  # no soft edge; in a PDF it would make cairo redraw the JPEG
            context.get_source().set_extend(cairo.EXTEND_PAD)
        context.paint_with_alpha(1 if together else opacity)
        context.restore()
        if raster:
            surface.finish()  # gives back the memory; a PDF reads its pictures at the end
        if together:
            context.pop_group_to_source()
            context.paint_with_alpha(opacity)

    @staticmethod
    def _draw_text(context, raster, box, style, color, align, valign, **_):
        _, _, w, h = box
        context.rectangle(0, 0, w, h)
        context.clip()
        context.scale(1 / MM, 1 / MM)
        context.set_source_rgb(*_color(color))
        with _lock, _Text(context, *style) as laid:
            laid.draw(w * MM, h * MM, align, valign)

    def _draw(self, context, view, raster=False):
        """`context` measures in mm, from the corner of the page."""
        (start, end), fold, inner = view.shown, view.fold, view.inner
        context.translate(-view.x, -view.y)
        context.rectangle(start, view.y, end - start, view.height)
        context.clip()
        for _, kind, values in sorted(self.content.get(view.key, []), key=lambda c: c[0]):
            context.save()
            if inner:
                values, other = self._at_fold(values, view)
                if other:  # only its border or shadow can reach this page
                    context.rectangle(start if view.left else fold, view.y,
                                      end - start - inner, view.height)
                    context.clip()
            left, top, w, h = values['box']
            context.translate(left + w / 2, top + h / 2)
            context.rotate(math.radians(values['turn']))
            context.translate(-w / 2, -h / 2)
            (self._draw_photo if kind == 'photo' else self._draw_text)(context, raster, **values)
            context.restore()

    @staticmethod
    def _at_fold(values, view):
        """Let what ends at the fold run on into the bleed there."""
        straight = 'full' in values and not values['radius']
        old = values['box']
        box, other = geometry.inner_bleed(old, values['turn'], view.left, view.fold, view.inner)
        if not straight or box is old:
            return values, other
        least = [v / values['zoom'] for v in values['full']]  # just covers the old box
        grow = max(box[2] / least[0], box[3] / least[1]) * values['zoom']
        return {**values, 'box': box, 'full': tuple(v * grow for v in least)}, other

    def _pdf(self, path, views):
        surface = cairo.PDFSurface(str(path), 1, 1)
        surface.restrict_to_version(cairo.PDF_VERSION_1_4)
        for view in views:
            surface.set_size(view.width * MM, view.height * MM)
            context = cairo.Context(surface)
            context.scale(MM, MM)
            self._draw(context, view)
            surface.show_page()
        surface.finish()
        pdf_boxes.add_boxes(path, [[v * MM for v in view.cuts()] for view in views],
                            adjust.SRGB_BYTES)

    def _jpg(self, view):
        width, height = view.width, view.height
        ppi = min(PPI, 25.4 * math.sqrt(MAX_PIXELS / (width * height)))
        size = [max(1, round(v / 25.4 * ppi)) for v in (width, height)]
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, *size)
        context = cairo.Context(surface)
        context.set_source_rgb(1, 1, 1)
        context.paint()
        context.scale(size[0] / width, size[1] / height)
        self._draw(context, view, raster=True)
        surface.flush()
        image = Image.frombytes('RGB', size, bytes(surface.get_data()), 'raw', 'BGRX',
                                surface.get_stride())
        for quality in (95, 90, 80, 70):
            data = io.BytesIO()
            image.save(data, 'JPEG', quality=quality, subsampling=0, dpi=(ppi, ppi),
                       icc_profile=adjust.SRGB_BYTES)
            if not self.rules['limit'] or data.tell() < self.rules['limit'] * 1e6:
                break
        return data.getvalue()

    def _check(self, path, limit):
        size = path.stat().st_size / 1e6
        if limit and size > limit:
            self.notes.append(f'{"The cover" if "cover" in path.name else "The file"} is '
                              f'{size:.0f} MB, but {self.rules["name"]} accepts {limit} MB')

    def save(self, output):
        """`output` is the path without an ending; `files` has the endings that were made."""
        views = self._views()
        if self.goal['format'] == 'jpg':
            # Twice as fine as the page, so that it stays sharp when it is drawn.
            self._prepare(2 * PPI)
            if self.goal['cover'] == 'apart':
                views.append(self._cover())
            with zipfile.ZipFile(f'{output}.zip', 'w') as out, \
                    ThreadPoolExecutor(self.workers) as pool:
                large = []
                for at in range(0, len(views), self.workers):  # not all pages in the memory
                    some = views[at:at + self.workers]
                    for view, data in zip(some, pool.map(self._jpg, some)):
                        out.writestr(f'{view.name}.jpg', data)
                        if self.rules['limit'] and len(data) > self.rules['limit'] * 1e6:
                            large.append(view.name)
            if large:
                self.notes.append(f'{", ".join(large)}: larger than the {self.rules["limit"]} MB '
                                  f'that {self.rules["name"]} accepts')
            self.files = ['.zip']
            return
        ppi, limit = self.rules.get('ppi'), self.rules['limit']
        self._prepare(ppi)
        if not ppi and limit and \
                sum(p.stat().st_size for p in set(self.pictures.values())) > .95e6 * limit:
            self._prepare(PPI)
            self.notes.append(f'Photos were made smaller, to {PPI} dpi, because '
                              f'{self.rules["name"]} accepts {limit} MB')
        self._pdf(f'{output}.pdf', views)
        self._check(Path(f'{output}.pdf'), limit)
        self.files = ['.pdf']
        if self.goal['cover'] == 'apart':
            self._pdf(f'{output}-cover.pdf', [self._cover()])
            self._check(Path(f'{output}-cover.pdf'), self.rules.get('coverLimit', limit))
            self.files.append('-cover.pdf')


class Glance(Sheets):
    """Draws the first spread of an album that is `plain`, as a JPEG of 1000 pixels wide."""

    def __init__(self, data, folder):
        super().__init__(data, folder)
        self.keys = data['spreads']

    def save(self, output):
        view = next(v for v in (self._cover(), *self._views()) if v.key in self.keys)
        scale = 1000 / view.width
        self._prepare(2 * 25.4 * scale)
        surface = cairo.ImageSurface(cairo.FORMAT_RGB24, 1000, round(view.height * scale))
        context = cairo.Context(surface)
        context.set_source_rgb(1, 1, 1)
        context.paint()
        context.scale(scale, scale)
        self._draw(context, view, raster=True)
        surface.flush()
        size = surface.get_width(), surface.get_height()
        Image.frombytes('RGB', size, bytes(surface.get_data()), 'raw', 'BGRX',
                        surface.get_stride()).save(output, 'JPEG', quality=80)
