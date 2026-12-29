import unittest

from mtfont.metrics import Bitmap, Difference, compare_bitmaps


class CompareBitmapsTests(unittest.TestCase):
    def test_exact_overlap(self):
        a = Bitmap(2, 5, 2, 2, bytes([10, 0, 20, 5]))
        b = Bitmap(2, 5, 2, 2, bytes([4, 0, 25, 5]))

        result = compare_bitmaps(a, b)

        self.assertEqual(
            (result.left, result.top, result.width, result.height),
            (2, 5, 2, 2),
        )
        self.assertEqual(result.reference, a.pixels)
        self.assertEqual(result.candidate, b.pixels)
        self.assertEqual(result.delta, bytes([6, 0, 5, 0]))
        self.assertAlmostEqual(result.ink_error, (6 + 5) / (10 + 25 + 5))
        self.assertEqual(result.peak, 6)

    def test_translation_with_negative_coordinates(self):
        a = Bitmap(0, 2, 2, 2, bytes([1, 2, 3, 4]))
        b = Bitmap(-1, 1, 2, 2, bytes([10, 20, 30, 40]))

        result = compare_bitmaps(a, b)

        self.assertEqual(
            (result.left, result.top, result.width, result.height),
            (-1, 2, 3, 3),
        )
        self.assertEqual(
            result.reference,
            bytes([0, 1, 2, 0, 3, 4, 0, 0, 0]),
        )
        self.assertEqual(
            result.candidate,
            bytes([0, 0, 0, 10, 20, 0, 30, 40, 0]),
        )
        self.assertEqual(
            result.delta,
            bytes([0, 1, 2, 10, 17, 4, 30, 40, 0]),
        )
        self.assertAlmostEqual(result.ink_error, 104 / 107)
        self.assertEqual(result.peak, 40)

    def test_disjoint(self):
        a = Bitmap(0, 1, 1, 1, bytes([5]))
        b = Bitmap(3, -1, 1, 1, bytes([7]))

        result = compare_bitmaps(a, b)

        self.assertEqual(
            (result.left, result.top, result.width, result.height),
            (0, 1, 4, 3),
        )
        self.assertEqual(
            result.reference,
            bytes([5, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]),
        )
        self.assertEqual(
            result.candidate,
            bytes([0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 7]),
        )
        self.assertEqual(
            result.delta,
            bytes([5, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 7]),
        )
        self.assertAlmostEqual(result.ink_error, 1.0)
        self.assertEqual(result.peak, 7)

    def test_empty_bitmaps(self):
        zero = Bitmap(0, 0, 0, 0, b"")
        zero_width = Bitmap(100, 50, 0, 7, b"")
        zero_height = Bitmap(-3, -8, 4, 0, b"")

        expected = Difference(0, 0, 0, 0, b"", b"", b"", 0.0, 0)
        self.assertEqual(compare_bitmaps(zero, zero), expected)
        self.assertEqual(compare_bitmaps(zero_width, zero_height), expected)

    def test_empty_bitmap_with_nonempty_bitmap(self):
        empty = Bitmap(5, 5, 0, 3, b"")
        glyph = Bitmap(0, 0, 1, 1, bytes([9]))

        result = compare_bitmaps(empty, glyph)

        self.assertEqual(
            (result.left, result.top, result.width, result.height),
            (0, 0, 1, 1),
        )
        self.assertEqual(result.reference, bytes([0]))
        self.assertEqual(result.candidate, bytes([9]))
        self.assertEqual(result.delta, bytes([9]))
        self.assertAlmostEqual(result.ink_error, 1.0)
        self.assertEqual(result.peak, 9)

    def test_zero_denominator_metric(self):
        blank = Bitmap(0, 0, 2, 1, bytes([0, 0]))

        result = compare_bitmaps(blank, blank)

        self.assertEqual(result.delta, bytes([0, 0]))
        self.assertEqual(result.ink_error, 0.0)
        self.assertEqual(result.peak, 0)

    def test_rejects_invalid_dimensions_and_sizes(self):
        with self.assertRaises(ValueError):
            Bitmap(0, 0, -1, 2, b"")
        with self.assertRaises(ValueError):
            Bitmap(0, 0, 2, -1, b"")
        with self.assertRaises(ValueError):
            Bitmap(0, 0, 2, 2, bytes([0, 0, 0]))
        with self.assertRaises(ValueError):
            Bitmap(0, 0, 2, 2, bytes([0, 0, 0, 0, 0]))
        with self.assertRaises(ValueError):
            Bitmap(0, 0, 0, 2, bytes([0]))

    def test_rejects_oversized_aligned_box_before_allocating(self):
        pixel = Bitmap(0, 0, 1, 1, bytes([1]))

        with self.assertRaises(ValueError):
            compare_bitmaps(pixel, Bitmap(4096, 0, 1, 1, bytes([2])))
        with self.assertRaises(ValueError):
            compare_bitmaps(pixel, Bitmap(0, -4096, 1, 1, bytes([2])))
        with self.assertRaises(ValueError):
            compare_bitmaps(pixel, Bitmap(4095, -2047, 1, 1, bytes([2])))


if __name__ == "__main__":
    unittest.main()
