"""Round-trip compact MTF2 output through both decoders."""

import os
import random
import unittest

from mtfont.decoder import Pack
from mtfont.encoder import encode
from mtfont.model import Glyph, Metrics
from mtfont.native import NativePack

METRICS = Metrics(256, 192, -64, 0)


class CompactTest(unittest.TestCase):
    def check_both(self, shapes, **options):
        raw = encode(METRICS, shapes, grid=256, **options)
        p = Pack(raw)
        native = NativePack(raw) if os.environ.get("MTFONT_HOST_LIB") else None
        self.assertEqual(list(p.codes()), sorted(shapes))
        for cp, g in shapes.items():
            self.assertEqual(p.glyph(cp), g)
            if native:
                self.assertEqual(native.outline(cp).glyph(), g)
        return raw, p

    def test_compact_roundtrip_and_metadata(self):
        rects = (
            ((-12, -9, 1), (3, -9, 1), (3, 4, 1), (-12, 4, 1)),
            ((5, -8, 1), (14, -8, 1), (14, 7, 1), (5, 7, 1)),
            ((-2, 5, 1), (9, 5, 1), (9, 15, 1), (-2, 15, 1)),
        )
        curve = (
            (0, 0, 1),
            (4, -2, 0),
            (8, 0, 1),
            (10, 5, 0),
            (8, 10, 1),
            (4, 12, 0),
            (0, 10, 1),
            (-2, 5, 0),
        )
        shapes = {}
        for i in range(35):
            cp = 0x1000 + i * 7
            advance = 256 if i % 4 else (0, 300, 512, 65535)[(i // 4) % 4]
            if i in (4, 19):
                shapes[cp] = Glyph(advance, ())
                continue
            dx, dy = (i % 7) - 3, (i * 3 % 9) - 4
            contours = tuple(
                tuple((x + dx, y + dy, t) for x, y, t in c) for c in rects + (curve,)
            )
            if i % 2:
                contours = tuple(tuple(reversed(c)) for c in contours)
            shapes[cp] = Glyph(advance, contours)

        raw, p = self.check_both(shapes, compact=True, target=4, metadata="example")
        self.assertEqual(raw[:4], b"MTF2")
        self.assertEqual(p.metadata, "example")
        reverse = dict(reversed(shapes.items()))
        self.assertEqual(
            raw,
            encode(METRICS, reverse, grid=256, compact=True, target=4, metadata="example"),
        )
        self.assertEqual(raw, encode(METRICS, shapes, target=4, metadata="example"))
        with self.assertRaisesRegex(ValueError, "MTF2"):
            encode(METRICS, shapes, compact=False)

    def test_one_nonrectangular_contour_1024_points(self):
        pts = tuple(
            (((i * 37) % 301) - 150, ((i * 53) % 281) - 140, i & 1) for i in range(1024)
        )
        raw, _ = self.check_both({0x20001: Glyph(720, (pts,))}, compact=True, target=4)
        self.assertEqual(raw[:4], b"MTF2")

    def test_max_contours(self):
        contours = tuple(
            (
                ((i % 32) + (i // 32) * 3, -5, 1),
                ((i % 32) + (i // 32) * 3 + 4, -5, 1),
                ((i % 32) + (i // 32) * 3 + 2, 3, 1),
            )
            for i in range(255)
        )
        raw, _ = self.check_both({0x20002: Glyph(512, contours)}, compact=True, target=4)
        self.assertEqual(raw[:4], b"MTF2")

    def test_blank_only(self):
        _, pack = self.check_both({32: Glyph(0, ()), 0x3000: Glyph(65535, ())}, compact=True)
        self.assertEqual(pack.templates, [])
        self.assertEqual(bytes(pack.data), bytes.fromhex("02 04 00 10 00 90 ff ff"))

    def test_wide_block_followed_by_short_block(self):
        rng = random.Random(781)
        shapes = {
            i: Glyph(
                256,
                (
                    tuple(
                        (rng.randrange(-16383, 16384), rng.randrange(-16383, 16384), 1)
                        for _ in range(320)
                    ),
                ),
            )
            for i in range(16)
        }
        shapes[16] = Glyph(256, ())
        _, pack = self.check_both(shapes, compact=True)
        self.assertEqual(pack.data[0], 0)
        self.assertGreater(pack.spans[0][1] - pack.spans[0][0], 255)
        self.assertNotEqual(pack.data[pack.spans[15][1]], 0)

    def test_extreme_deltas_and_residual_escape(self):
        def bar(x):
            return Glyph(640, (((x, -5, 1), (-x, -5, 1), (-x, 8, 1), (x, 8, 1)),))

        self.check_both({0: bar(-16383), 1: bar(-16383), 2: bar(16383)}, compact=True)
        for x in (-16383, -65, -64, 158, 159, 414, 415, 16383):
            with self.subTest(x=x):
                self.check_both({42: Glyph(255, (((x, 0, 1),),))}, compact=True)

    def test_optimizer_lossless_deterministic_and_bounded(self):
        if not os.environ.get("MTFONT_HOST_LIB"):
            self.skipTest("MTFONT_HOST_LIB unset")

        def rect(x, y, w, h):
            return ((x, y, 1), (x + w, y, 1), (x + w, y + h, 1), (x, y + h, 1))

        pts = tuple(
            (((i * 37) % 301) - 150, ((i * 53) % 281) - 140, i & 1) for i in range(1024)
        )
        shapes = {
            32: Glyph(0, ()),
            0x20000: Glyph(65535, (pts,)),
            0x1F600: Glyph(
                513,
                tuple(rect(i % 9, i // 9, 3 + i % 17, 2 + i % 11) for i in range(255)),
            ),
            65: Glyph(
                300, (rect(-16383, -16383, 32766, 414), rect(-415, -16383, 159, 32766))
            ),
            66: Glyph(640, (rect(-16383, -5, 32766, 13), rect(-64, 0, 159, 3))),
            0x10FFFF: Glyph(
                1024, (rect(158, -16383, 256, 16383), rect(415, 0, 65, 414))
            ),
        }
        base = encode(METRICS, shapes, grid=256, compact=True, target=4, optimize=False)
        raw, _ = self.check_both(shapes, compact=True, target=4, optimize=True)
        self.assertLessEqual(len(raw), len(base))
        self.assertEqual(
            raw,
            encode(
                METRICS,
                dict(reversed(list(shapes.items()))),
                grid=256,
                compact=True,
                target=4,
                optimize=True,
            ),
        )
