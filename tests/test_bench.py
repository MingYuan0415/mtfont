import json
import os
import subprocess
import tempfile
import unittest


@unittest.skipUnless(os.environ.get("MTFONT_BENCH"), "MTFONT_BENCH not set")
class TestBench(unittest.TestCase):
    def setUp(self):
        from mtfont.encoder import encode
        from mtfont.model import Glyph, Metrics

        self.bench = os.environ["MTFONT_BENCH"]
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.raw = encode(
            Metrics(256, 200, -56, 0),
            {
                65: Glyph(200, (((0, 0, 1), (32, 0, 1), (8, 40, 1)),)),
                67: Glyph(200, ()),
            },
        )
        self.font = os.path.join(self.tmp.name, "sample.mtf")
        with open(self.font, "wb") as f:
            f.write(self.raw)

    def _run(self, *args):
        return subprocess.run([self.bench, *args], capture_output=True, text=True, check=False)

    def _check(self, result, passes):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        stats = json.loads(result.stdout)
        for key, value in {
            "glyphs": 2,
            "points": 3,
            "contours": 1,
            "max_points": 3,
            "max_contours": 1,
            "passes": passes,
            "file_bytes": len(self.raw),
        }.items():
            self.assertEqual(stats[key], value)
        self.assertGreaterEqual(stats["scratch_bytes"], 0)
        self.assertGreaterEqual(stats["mean_us"], 0)
        return stats

    def test_default_and_explicit_passes(self):
        self._check(self._run(self.font), 3)
        self._check(self._run(self.font, "1"), 1)
        self._check(self._run(self.font, "2"), 2)

    def test_benchmark_with_raster(self):
        result = self._check(self._run(self.font, "2", "32"), 2)
        self.assertEqual(result["px"], 32)
        self.assertEqual(result["max_bitmap_bytes"], 4 * 5)
        self.assertGreater(result["raster_bytes"], 0)
        for invalid in ("0", "1025", "24.0"):
            self.assertEqual(self._run(self.font, "1", invalid).returncode, 2)

    def test_bad_number_of_passes(self):
        for bad in ("0", "1001", "x", "-1"):
            with self.subTest(passes=bad):
                result = self._run(self.font, bad)
                self.assertEqual(result.returncode, 2)
                self.assertTrue(result.stderr.strip())

    def test_missing_and_corrupt_input(self):
        corrupt = os.path.join(self.tmp.name, "corrupt.mtf")
        with open(corrupt, "wb") as f:
            f.write(b"not an mtf font")
        for path in (os.path.join(self.tmp.name, "missing.mtf"), corrupt):
            with self.subTest(path=path):
                result = self._run(path)
                self.assertEqual(result.returncode, 1)
                self.assertTrue(result.stderr.strip())
