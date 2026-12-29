import unittest

from mtfont.decoder import Pack
from mtfont.encoder import encode
from mtfont.model import Glyph, Metrics

METRICS = Metrics(256, 200, -50, 25)
ROUND_METRICS = Metrics(1000, 850, -250, 100)


def simple_glyph(advance=600, x=0, y=0):
    return Glyph(advance, (((x, y, 1), (x + 40, y, 1), (x, y + 40, 1)),))


class ShapeTests(unittest.TestCase):
    def test_unicode_codes_sorted_with_gaps_and_missing_lookup(self):
        source = {
            0x1F643: simple_glyph(640),
            0x41: simple_glyph(410),
            0x10FFFF: simple_glyph(900, 80),
            0x20AC: simple_glyph(500, 40),
        }
        pack = Pack(encode(METRICS, source))
        self.assertEqual(list(pack.codes()), [0x41, 0x20AC, 0x1F643, 0x10FFFF])
        self.assertEqual([pack.lookup(cp) for cp in sorted(source)], [0, 1, 2, 3])
        for cp, glyph in source.items():
            self.assertEqual(pack.glyph(cp), glyph)
        with self.assertRaises(KeyError):
            pack.lookup(0x1F642)

    def test_empty_advancing_glyph(self):
        glyph = Glyph(525, ())
        glyphs = {0x20: glyph, 0x41: simple_glyph(300)}
        pack = Pack(encode(METRICS, glyphs))
        self.assertEqual(pack.glyph(0x20), glyph)
        self.assertEqual(pack.glyph(0x20).advance, 525)
        self.assertEqual(pack.glyph(0x41), glyphs[0x41])

    def test_opposite_winding_and_multiple_contours(self):
        left = ((0, 0, 1), (60, 0, 1), (60, 40, 1), (0, 40, 1))
        right = ((100, 0, 1), (100, 40, 1), (160, 40, 1), (160, 0, 1))
        glyph = Glyph(250, (left, right))
        pack = Pack(encode(METRICS, {0x42: glyph}))
        self.assertEqual(pack.glyph(0x42), glyph)

    def test_mixed_on_quadratic_cubic_and_signed_coordinates(self):
        contour = (
            (-90, -30, 1),
            (-40, -80, 2),
            (40, 80, 2),
            (100, -20, 1),
            (140, 60, 0),
            (180, -40, 1),
            (-70, 100, 1),
            (-120, 20, 1),
        )
        glyph = Glyph(700, (contour,))
        pack = Pack(encode(METRICS, {0x43: glyph}))
        self.assertEqual(pack.glyph(0x43), glyph)

    def test_round_trip_rounds_coordinates_at_grid_256_units_1000(self):
        contour = (
            (0, 0, 1),
            (200, 0, 1),
            (200, 120, 1),
            (4, 120, 1),
            (4, -100, 1),
            (-100, -100, 1),
            (-100, 200, 1),
            (-1, 200, 1),
        )
        expected = (
            (0, 0, 1),
            (51, 0, 1),
            (51, 31, 1),
            (1, 31, 1),
            (1, -26, 1),
            (-26, -26, 1),
            (-26, 51, 1),
            (0, 51, 1),
        )
        pack = Pack(encode(ROUND_METRICS, {0x44: Glyph(750, (contour,))}, grid=256))
        self.assertEqual(pack.glyph(0x44), Glyph(750, (expected,)))
        self.assertEqual(pack.metrics, ROUND_METRICS)
        self.assertEqual(pack.grid, 256)

    def test_utf8_metadata_round_trip(self):
        text = "café λ 字 🙂"
        pack = Pack(encode(METRICS, {0x45: simple_glyph()}, metadata=text))
        self.assertEqual(pack.metadata, text)

    def test_repeated_encode_is_deterministic(self):
        glyphs = {
            0x1F600: simple_glyph(650, 20, 10),
            0x41: Glyph(0, ()),
        }
        first = encode(METRICS, glyphs, target=48, metadata="repeat")
        second = encode(METRICS, glyphs, target=48, metadata="repeat")
        self.assertIsInstance(first, bytes)
        self.assertEqual(first, second)

    def test_seventy_synthetic_contours_in_one_glyph(self):
        contours = tuple(
            ((i * 20, 0, 1), (i * 20 + 10, 0, 1), (i * 20 + 5, 10, 1)) for i in range(70)
        )
        glyph = Glyph(1600, contours)
        pack = Pack(encode(METRICS, {0x46: glyph}))
        self.assertEqual(len(pack.glyph(0x46).contours), 70)
        self.assertEqual(pack.glyph(0x46), glyph)


if __name__ == "__main__":
    unittest.main()
