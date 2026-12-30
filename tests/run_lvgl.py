"""Generate the LVGL smoke-test input entirely from geometric primitives."""

import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from mtfont.encoder import encode
from mtfont.model import Glyph, Metrics


def main():
    shapes = {
        32: Glyph(128, ()),
        65: Glyph(240, (((0, 0, 1), (192, 0, 1), (192, 192, 1), (0, 192, 1)),)),
        66: Glyph(224, (((8, -12, 1), (208, 0, 1), (144, 206, 1)),)),
    }
    # Mix full-width and narrow advances. Include collisions in the bitmap and
    # layout caches while keeping code points distinct from glyph indexes.
    for i in range(144):
        x, y = 44 + i, 160 - i
        shapes[0x400 + 2 * i] = Glyph(x + 24, (((0, 0, 1), (x, 0, 1), (x, y, 1), (0, y, 1)),))
    with TemporaryDirectory() as directory:
        path = Path(directory) / "shapes.mtf"
        for compact in (False, True):
            path.write_bytes(encode(Metrics(256, 208, -48, 0), shapes, compact=compact))
            subprocess.run([sys.argv[1], path], check=True)


if __name__ == "__main__":
    main()
