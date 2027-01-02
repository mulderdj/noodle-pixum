"""Run as `python svg.py in.svg out.png`: draw an untrusted SVG, 4000 px on its long side.

A separate process, so that a hostile or broken file can only take down itself.
"""
import ctypes
import resource
import sys
from pathlib import Path

import cairosvg
from cairosvg.surface import PNGSurface

LONG_SIDE = 4000
FONTS = Path(__file__).resolve().parent / 'static' / 'fonts' / 'print'


class Size(PNGSurface):
    """Only finds out how large the drawing wants to be."""

    def _create_surface(self, width, height):
        raise StopIteration(max(width, height))


if __name__ == '__main__':
    resource.setrlimit(resource.RLIMIT_AS, (2 << 30, 2 << 30))
    resource.setrlimit(resource.RLIMIT_CPU, (40, 40))
    try:  # for texts in the drawing; a server may have no fonts of its own
        ctypes.CDLL('libfontconfig.so.1').FcConfigAppFontAddDir(None, str(FONTS).encode())
    except OSError:
        pass
    with open(sys.argv[1], 'rb') as file:
        data = file.read()
    # CairoSVG ignores links to other files and sites unless told otherwise (unsafe=True).
    try:
        Size.convert(bytestring=data)
    except StopIteration as found:
        scale = LONG_SIDE / found.value
    cairosvg.svg2png(bytestring=data, scale=scale, write_to=sys.argv[2])
