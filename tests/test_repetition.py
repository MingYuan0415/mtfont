"""Round-trip repeated contour groups with independent expected geometry."""

import os
import unittest

from mtfont.decoder import Pack
from mtfont.encoder import encode
from mtfont.model import Glyph, Metrics
from mtfont.native import NativePack

METRICS = Metrics(1000, 800, -200, 0)
UNITS, GRID = 1000, 320


def q(value):
    return (value * GRID + UNITS // 2) // UNITS


def quant_glyph(glyph):
    return Glyph(
        glyph.advance,
        tuple(tuple((q(x), q(y), t) for x, y, t in c) for c in glyph.contours),
    )


class RepetitionTest(unittest.TestCase):
    def test_repeated_groups_and_phase_deltas(self):
        rect = ((-40, -30, 1), (70, -30, 1), (70, 60, 1), (-40, 60, 1))
        curve = (
            (-25, 10, 1),
            (15, -55, 0),
            (55, 5, 1),
            (30, 65, 0),
            (-5, 80, 1),
            (-45, 50, 0),
        )
        groups = []
        for size in (3, 4, 5):
            groups.append(
                tuple(
                    tuple(
                        (x + 90 * k, y + 45 * k, t)
                        for x, y, t in (rect if k % 2 == 0 else curve)
                    )
                    for k in range(size)
                )
            )
        shapes = {}
        for i in range(72):
            group = groups[i % 3]
            contours = []
            # Change only the preceding context while the common group stays identical.
            for k in range(i % 4):
                contours.append(tuple((x - 120 + i * 7 + k * 5, y - 60, t) for x, y, t in rect))
            # Same group at different contour offsets and different x/y translations.
            for rep in range(2 + (i % 3)):
                dx, dy = -230 + 137 * rep + (i % 6) * 13, -170 + 89 * rep - (i % 3) * 11
                instance = [tuple((x + dx, y + dy, t) for x, y, t in c) for c in group]
                if rep == 1 and i % 3 == 1:
                    # Nonidentical local mutation on one axis only.
                    instance[0] = tuple((x + 17, y, t) for x, y, t in instance[0])
                contours.extend(instance)
            if i % 6 == 5:
                contours.extend(
                    tuple((x + 411, y - 307, t) for x, y, t in c) for c in group[:2]
                )
            advance = (0, 700, 850, 512)[i % 4]
            shapes[0x4000 + i * 3] = Glyph(advance, tuple(contours))

        options = {"grid": GRID, "target": 4}
        raw = encode(METRICS, shapes, **options)
        expected = {cp: quant_glyph(g) for cp, g in shapes.items()}
        packs = [Pack(raw)]
        if os.environ.get("MTFONT_HOST_LIB"):
            packs.append(NativePack(raw))
        order = sorted(shapes)[::3] + sorted(shapes)[2::3] + sorted(shapes)[1::3]
        for p in packs:
            for cp in order:
                got = p.glyph(cp) if isinstance(p, Pack) else p.outline(cp).glyph()
                self.assertEqual(got, expected[cp], cp)
        reverse = dict(reversed(shapes.items()))
        self.assertEqual(raw, encode(METRICS, reverse, **options))
        if os.environ.get("MTFONT_HOST_LIB"):
            small = encode(METRICS, shapes, optimize=True, **options)
            self.assertLessEqual(len(small), len(raw))
            py, native = Pack(small), NativePack(small)
            for cp in order:
                self.assertEqual(py.glyph(cp), expected[cp])
                self.assertEqual(native.outline(cp).glyph(), expected[cp])


if __name__ == "__main__":
    unittest.main()
