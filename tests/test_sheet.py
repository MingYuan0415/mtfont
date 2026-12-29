"""Tests for the offline HTML proof sheet."""

import base64
import unittest

from mtfont.metrics import Difference
from mtfont.sheet import proof_html


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


class ProofHtmlTests(unittest.TestCase):
    def test_renders_rows_canvases_and_pixels(self) -> None:
        diff = Difference(
            left=-1,
            top=4,
            width=2,
            height=2,
            reference=bytes([0, 64, 192, 255]),
            candidate=bytes([0, 128, 128, 255]),
            delta=bytes([0, 64, 64, 0]),
            ink_error=0.125,
            peak=64,
        )
        page = proof_html("Demo proof", [(0x41, 24, diff), (0x1F600, 32, diff)])
        self.assertIn("U+0041", page)
        self.assertIn("24 px", page)
        self.assertIn("U+1F600", page)
        self.assertIn("32 px", page)
        self.assertIn("12.5%", page)
        self.assertIn("Peak <strong>64</strong>", page)
        self.assertEqual(page.count("<canvas "), 6)
        for raw in (diff.reference, diff.candidate, diff.delta):
            self.assertIn(f'data-pixels="{b64(raw)}"', page)
        self.assertEqual(page.count('width="2" height="2"'), 6)
        self.assertIn('type="range"', page)
        self.assertIn("Sort by ink error", page)

    def test_empty_glyph_is_shown_distinctly(self) -> None:
        diff = Difference(0, 0, 0, 0, b"", b"", b"", 0.0, 0)
        page = proof_html("Empty case", [(0x20, 16, diff)])
        self.assertIn("U+0020", page)
        self.assertIn("16 px", page)
        self.assertIn("0.0%", page)
        self.assertIn("Empty glyph", page)
        self.assertNotIn("<canvas", page)

    def test_escapes_adversarial_title(self) -> None:
        title = '</title><script>globalThis.pwned = true</script><img src=x onerror=alert(1)> & "q"'
        page = proof_html(title, [])
        self.assertIn("&lt;/title&gt;&lt;script&gt;globalThis.pwned = true&lt;/script&gt;", page)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", page)
        self.assertIn("&amp; &quot;q&quot;", page)
        self.assertNotIn("<img", page)
        self.assertNotIn("</title><script>", page)
        for external in ("http://", "https://", "@import", "url("):
            self.assertNotIn(external, page)

    def test_rejects_mismatched_pixel_buffers(self) -> None:
        diff = Difference(0, 0, 2, 1, b"\0\0", b"\0", b"\0\0", 0.0, 0)
        with self.assertRaises(ValueError):
            proof_html("Broken", [(0x41, 12, diff)])


if __name__ == "__main__":
    unittest.main()
