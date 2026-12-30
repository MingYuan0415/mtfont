import os
import unittest

from mtfont.decoder import Pack
from mtfont.encoder import encode
from mtfont.model import Glyph, Metrics, quantize
from mtfont.native import NativePack


def box(glyph):
    pts = [(x, y) for c in glyph.contours for x, y, _ in c]
    if not pts:
        return None
    xs, ys = zip(*pts)
    return min(xs), min(ys), max(xs), max(ys)


@unittest.skipUnless(os.environ.get("MTFONT_HOST_LIB"), "requires MTFONT_HOST_LIB")
class FitTest(unittest.TestCase):
    def setUp(self):
        self.metrics = Metrics(2048, 1600, -400, 100)
        self.grid = 384

        def on(x, y):
            return x, y, 1

        def off(x, y):
            return x, y, 0

        cubic = ((on(0, 0), (100, 500, 2), (200, 500, 2), on(300, 0)),)
        off_start = ((off(-50, 20), off(150, 300), off(350, -40), on(400, 0)),)
        long_chain = (
            (on(0, 0),) + tuple(off(50 * i, 200 - 30 * i) for i in range(1, 9)) + (on(500, 0),),
        )
        # Two quadratic runs (3 and 2 controls); second run closes to the first point.
        chain_a = (
            (
                on(-200, -100),
                off(-100, 400),
                off(0, 500),
                off(100, 400),
                on(300, -100),
                off(400, 300),
                off(500, 300),
                off(600, -100),
            ),
        )
        # Two runs (2 and 4 controls); trailing controls close to contour start.
        chain_b = (
            (
                on(0, 0),
                off(100, 200),
                off(200, 200),
                on(300, 0),
                off(350, -150),
                off(400, -200),
                off(450, -150),
                off(500, 0),
            ),
        )
        self.glyphs = {
            65: Glyph(600, chain_a),
            66: Glyph(620, chain_b),
            67: Glyph(600, ()),
            68: Glyph(500, cubic),
            69: Glyph(450, off_start),
            70: Glyph(550, long_chain),
        }

    def check_agree(self, raw, codes):
        py, native = Pack(raw), NativePack(raw)
        out = {}
        for cp in codes:
            g = py.glyph(cp)
            self.assertEqual(g, native.outline(cp).glyph())
            out[cp] = g
        return out

    def test_fit_preserves_unselected_and_special_glyphs(self):
        selected = set(self.glyphs) - {66}
        fit = encode(self.metrics, self.glyphs, grid=self.grid, fit_codes=selected)
        decoded = self.check_agree(fit, self.glyphs)
        for cp in (66, 67, 68, 69, 70):
            self.assertEqual(
                decoded[cp], quantize(self.glyphs[cp], self.metrics.units, self.grid)
            )
        self.assertEqual(
            fit,
            encode(
                self.metrics,
                dict(reversed(list(self.glyphs.items()))),
                grid=self.grid,
                fit_codes=selected,
            ),
        )
        base = self.check_agree(encode(self.metrics, self.glyphs, grid=self.grid), self.glyphs)
        for cp in (65, 66):
            self.assertEqual(decoded[cp].advance, base[cp].advance)
            self.assertEqual(len(decoded[cp].contours), len(base[cp].contours))
            self.assertEqual(box(decoded[cp]), box(base[cp]))

    def test_large_source_is_checked_after_scaling(self):
        glyphs = {32: Glyph(120, ())}
        for cp, x in enumerate((27000, 33000, 40000), start=65):
            glyphs[cp] = Glyph(320, (((x, 10, 1), (x, 200, 1), (0, 300, 1)),))
        raw = encode(self.metrics, glyphs, grid=320, fit_codes={65, 66})
        decoded = self.check_agree(raw, glyphs)
        for cp in glyphs:
            self.assertEqual(decoded[cp], quantize(glyphs[cp], self.metrics.units, 320))

    def test_disjoint_fit_does_not_bypass_quantization(self):
        raw = encode(self.metrics, self.glyphs, grid=self.grid, fit_codes={0x1F600})
        decoded = self.check_agree(raw, self.glyphs)
        for cp, glyph in self.glyphs.items():
            self.assertEqual(decoded[cp], quantize(glyph, self.metrics.units, self.grid))

    def test_peak_correction_keeps_the_other_contour(self):
        from mtfont.optimizer import Geometry
        from mtfont.proof import limit_peaks

        a = ((0, 0, 1), (60, 0, 1), (60, 80, 1), (0, 80, 1))
        b = tuple((x + 100, y, tag) for x, y, tag in a)
        plan = Geometry({65: Glyph(320, (a, b))}, [65], 320, 320, {65})
        plan.points[[1, 2], 0] += 3
        plan.points[[4, 7], 0] += 1
        expected = plan.glyph(0, 320).contours[1]
        limit_peaks(plan)
        self.assertEqual(plan.glyph(0, 320).contours, (a, expected))

    def test_blank_only_corpus_with_fit(self):
        glyphs = {32: Glyph(500, ()), 160: Glyph(520, ())}
        raw = encode(self.metrics, glyphs, grid=self.grid, fit_codes=set(glyphs))
        decoded = self.check_agree(raw, glyphs)
        for cp, g in glyphs.items():
            self.assertEqual(decoded[cp], quantize(g, self.metrics.units, self.grid))
