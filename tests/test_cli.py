import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mtfont.encoder import encode
from mtfont.model import Glyph, Metrics

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipUnless(os.environ.get("MTFONT_HOST_LIB"), "MTFONT_HOST_LIB is required")
class CliTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.pack = self.tmp / "font.mtf"
        self.pack.write_bytes(
            encode(
                Metrics(256, 200, -56, 0),
                {
                    32: Glyph(64, ()),
                    65: Glyph(200, (((0, 0, 1), (128, 0, 1), (128, 128, 1), (0, 128, 1)),)),
                },
                metadata="hello",
            )
        )
        self.out = self.tmp / "out.pgm"
        self.out.write_bytes(b"KEEP")

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, "-B", "-m", "mtfont", *map(str, args)],
            cwd=ROOT,
            env=os.environ.copy(),
            capture_output=True,
            text=True,
        )

    def assert_failed(self, *args):
        r = self.run_cli(*args)
        self.assertNotEqual(r.returncode, 0)
        self.assertNotIn("Traceback", r.stdout + r.stderr)
        return r

    def test_inspect_json(self):
        r = self.run_cli("inspect", self.pack, "--metadata", "--list-ranges")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(data["characters"], 2)
        self.assertEqual(data["metadata"], "hello")
        self.assertEqual(data["coverage"], "U+0020,U+0041")

    def test_verify(self):
        r = self.run_cli("verify", self.pack)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual((data["verified"], data["points"]), (2, 4))

    def test_render_glyph(self):
        out = self.tmp / "glyph.pgm"
        r = self.run_cli("render", self.pack, "A", "--size", 16, "-o", out)
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual((data["width"], data["height"]), (8, 8))
        self.assertEqual(out.read_bytes(), b"P5\n8 8\n255\n" + b"\x00" * 64)

    def test_render_space_is_white_1x1(self):
        out = self.tmp / "space.pgm"
        r = self.run_cli("render", self.pack, " ", "--size", 16, "-o", out)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(out.read_bytes(), b"P5\n1 1\n255\n\xff")

    def test_render_failures_preserve_output(self):
        for name, value, size in (("missing", "Z", 16), ("size", "A", 0), ("two", "AB", 16)):
            with self.subTest(name):
                self.out.write_bytes(b"KEEP")
                self.assert_failed("render", self.pack, value, "--size", size, "-o", self.out)
                self.assertEqual(self.out.read_bytes(), b"KEEP")

    def test_wrong_extension_not_created(self):
        out = self.tmp / "out.txt"
        self.assert_failed("render", self.pack, "A", "--size", 16, "-o", out)
        self.assertFalse(out.exists())

    def test_symlink_output_preserves_target(self):
        target = self.tmp / "target.pgm"
        target.write_bytes(b"KEEP")
        out = self.tmp / "link.pgm"
        try:
            os.symlink(target, out)
        except (AttributeError, NotImplementedError, OSError):
            self.skipTest("symlinks unavailable")
        self.assert_failed("render", self.pack, "A", "--size", 16, "-o", out)
        self.assertEqual(target.read_bytes(), b"KEEP")
        self.assertTrue(out.is_symlink())

    def test_corrupt_input_preserves_output(self):
        bad = self.tmp / "bad.mtf"
        bad.write_bytes(b"corrupt")
        self.assert_failed("render", bad, "A", "--size", 16, "-o", self.out)
        self.assertEqual(self.out.read_bytes(), b"KEEP")
