"""Exercise the wire limits with synthesized contours and advances."""

import os
import random
import unittest

from mtfont.decoder import Pack
from mtfont.encoder import encode
from mtfont.model import Glyph, Metrics
from mtfont.native import NativePack

METRICS = Metrics(256, 192, -64, 0)


class RoundTripTest(unittest.TestCase):
    def check_both(self, shapes, **options):
        raw = encode(METRICS, shapes, **options)
        p = Pack(raw)
        native = NativePack(raw) if os.environ.get("MTFONT_HOST_LIB") else None
        self.assertEqual(list(p.codes()), sorted(shapes))
        for cp, g in shapes.items():
            self.assertEqual(p.glyph(cp), g)
            if native:
                self.assertEqual(native.outline(cp).glyph(), g)
        return raw

    def test_max_points_and_contours(self):
        rect = ((-128, -128, 1), (128, -128, 1), (128, 128, 1), (-128, 128, 1))
        # 254 rectangles plus eight points fill both limits exactly.
        g = Glyph(65535, (rect,) * 254 + (rect + rect,))
        self.check_both({0: g, 0x10FFFF: Glyph(0, ())})
        for contours in [g.contours + (rect,), (rect * 256 + rect[:1],)]:
            with self.assertRaises(ValueError):
                encode(METRICS, {0: Glyph(1, contours)})

    def test_far_residuals(self):
        # A single shared prediction, including edge deltas of both signs
        # approaching the signed 16-bit limit. The outlier needs the raw escape.
        def bar(x):
            return Glyph(0, (((x, -5, 1), (-x, -5, 1), (-x, 8, 1), (x, 8, 1)),))

        self.check_both({0: bar(-16383), 1: bar(-16383), 2: bar(16383)})

    def test_blank_only(self):
        raw = self.check_both({0x20: Glyph(50, ()), 0x3000: Glyph(256, ())})
        self.assertEqual(Pack(raw).templates, [])

    def test_refinement_and_input_order(self):
        rng = random.Random(2024)
        shapes = {}
        for i in range(180):
            x, y = rng.randrange(-80, 80), rng.randrange(-90, 105)
            u, v = rng.randrange(1, 55), rng.randrange(1, 80)
            rect = ((x, y, 1), (x + u, y, 1), (x + u, y + v, 1), (x, y + v, 1))
            conic = ((x, y, 0), (x + u, y + v, 0), (x, -v, 1))
            cubic = ((x, y, 1), (x + u, -v, 2), (u, y + v, 2))
            shapes[i * 2 + 0x20000] = Glyph(256 + i % 4, (rect, conic, cubic))
        raw = self.check_both(shapes, target=6)
        self.assertEqual(raw, encode(METRICS, dict(reversed(shapes.items())), target=6))

    def test_illegal_inputs(self):
        for cp in (-1, 0xD800, 0xDFFF, 0x110000):
            with self.assertRaises(ValueError):
                encode(METRICS, {cp: Glyph(0, ())})
        for contour in [(), ((0, 0, 3),), ((0, 0, 2),), ((16384, 0, 1),)]:
            with self.assertRaises(ValueError):
                encode(METRICS, {1: Glyph(1, (contour,))})
        for options in [{"grid": 15}, {"grid": 16385}, {"target": 1}]:
            with self.assertRaises(ValueError):
                encode(METRICS, {1: Glyph(0, ())}, **options)
