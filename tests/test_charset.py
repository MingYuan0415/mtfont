import unittest

from mtfont.charset import format_ranges, parse_ranges


class ParseRangesTests(unittest.TestCase):
    def test_singles_prefix_case_and_spaces(self):
        self.assertEqual(
            parse_ranges(" 41 , u+0042,\tU+000043\n"),
            {0x41, 0x42, 0x43},
        )

    def test_ranges_and_six_digit_bounds(self):
        self.assertEqual(
            parse_ranges("U+0041-U+0043,U+D7FF-D7FF,U+10FFFF"),
            {0x41, 0x42, 0x43, 0xD7FF, 0x10FFFF},
        )
        self.assertEqual(parse_ranges("1-2"), {1, 2})

    def test_spaces_around_range_separator(self):
        self.assertEqual(parse_ranges(" 41 - 43 "), {0x41, 0x42, 0x43})

    def test_repeated_and_overlapping_ranges_are_coalesced(self):
        text = ",".join(["40-42,42-44,41-43"] * 100)
        self.assertEqual(parse_ranges(text), set(range(0x40, 0x45)))

    def test_rejects_empty_tokens(self):
        for text in ("", "   ", "41,", ",41", "41,,42", "41, ,42"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_ranges(text)

    def test_rejects_inverted_and_malformed_ranges(self):
        for text in (
            "5-3",
            "U+0045-U+0041",
            "41-",
            "-41",
            "-",
            "41-42-43",
            "41 - -42",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_ranges(text)

    def test_rejects_invalid_digits_and_signs(self):
        for text in (
            "U+",
            "U+G1",
            "+41",
            "-41",
            "0x41",
            "41U+42",
            "U+0041U+0042",
            "U + 41",
            "1234567",
            "U+1234567",
            "41-+42",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_ranges(text)

    def test_rejects_invalid_code_points(self):
        for text in (
            "D800",
            "DFFF",
            "U+D800-DFFF",
            "D7FF-E000",
            "U+110000",
            "10FFFF-110000",
        ):
            with self.subTest(text=text), self.assertRaises(ValueError):
                parse_ranges(text)


class FormatRangesTests(unittest.TestCase):
    def test_empty_input(self):
        self.assertEqual(format_ranges([]), "")
        self.assertEqual(format_ranges(iter(())), "")

    def test_sort_dedupe_merge_and_uppercase(self):
        self.assertEqual(
            format_ranges([0x1F600, 0x5A, 0x41, 0x43, 0x42, 0x41]),
            "U+0041-U+0043,U+005A,U+1F600",
        )

    def test_minimum_width_and_gaps(self):
        self.assertEqual(format_ranges([0, 0x10FFFF]), "U+0000,U+10FFFF")
        self.assertEqual(format_ranges([0x100, 0x101]), "U+0100-U+0101")

    def test_rejects_invalid_values(self):
        for values in (
            [-1],
            [0x110000],
            [0xD800],
            [0xDFFF],
            [True],
            ["41"],
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                format_ranges(values)


if __name__ == "__main__":
    unittest.main()
