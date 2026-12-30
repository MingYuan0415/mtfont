"""Build tiny TrueType and CFF sources in a temporary directory, then discard them."""

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from mtfont.cli import _destination, main
from mtfont.decoder import Pack


def synthetic_file(path, code=0x20001, chain=False):
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.t2CharStringPen import T2CharStringPen
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    quadratic = path.suffix == ".ttf"
    names = [".notdef", "blank", "curve"] + (["ascii"] if chain else [])
    fb = FontBuilder(1000, isTTF=quadratic)
    fb.setupGlyphOrder(names)
    fb.setupCharacterMap({32: "blank", code: "curve"} | ({65: "ascii"} if chain else {}))
    outlines = {}
    for name in names:
        pen = TTGlyphPen(None) if quadratic else T2CharStringPen(600, None)
        if chain and name in ("curve", "ascii"):
            pen.moveTo((0, 0))
            pen.qCurveTo((100, 1), (200, 2), (300, 1), (400, 0))
            pen.lineTo((400, 400))
            pen.lineTo((0, 400))
            pen.closePath()
        elif name == "curve":
            pen.moveTo((0, 0))
            if quadratic:
                pen.qCurveTo((250, 700), (500, 0))
            else:
                pen.curveTo((0, 600), (500, 600), (500, 0))
            pen.closePath()
        outlines[name] = pen.glyph() if quadratic else pen.getCharString()
    if quadratic:
        fb.setupGlyf(outlines)
    else:
        fb.setupCFF("Geometry", {"FullName": "Geometry", "FamilyName": "Geometry"}, outlines, {})
    fb.setupHorizontalMetrics({name: (600, 0) for name in names})
    fb.setupHorizontalHeader(ascent=800, descent=-200)
    fb.setupNameTable({"familyName": "Geometry", "styleName": "Regular"})
    fb.setupOS2(sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200)
    fb.setupPost()
    fb.save(path)


class DestinationTest(unittest.TestCase):
    def test_outputs_stay_outside_the_checkout(self):
        root = Path(__file__).resolve().parents[1]
        for suffix in (".mtf", ".html", ".pgm"):
            with self.assertRaisesRegex(ValueError, "outside"):
                _destination(root / "out" / ("demo" + suffix), suffix)

    def test_input_alias(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "input.mtf"
            with self.assertRaisesRegex(ValueError, "aliases"):
                _destination(path, ".mtf", path)


@unittest.skipUnless(
    os.environ.get("MTFONT_HOST_LIB") and importlib.util.find_spec("fontTools"),
    "requires the host library and tests/requirements.txt",
)
class PipelineTest(unittest.TestCase):
    def run_json(self, *args):
        result = io.StringIO()
        with contextlib.redirect_stdout(result):
            main(list(map(str, args)))
        return json.loads(result.getvalue())

    def test_only_the_mapping_is_borrowed(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            files = [root / "input.ttf", root / "input.otf"]
            for src in files:
                synthetic_file(src)
            notice = root / "notice.txt"
            notice.write_text("Synthetic curves · 图形", encoding="utf-8")
            for src, ref, tag in [(files[0], files[1], 0), (files[1], files[0], 2)]:
                with self.subTest(src=src.name):
                    self.assertEqual(self.run_json("analyze", src)["empty"], 1)
                    before = [p.read_bytes() for p in files]
                    out = root / "example.mtf"
                    stats = self.run_json(
                        "build",
                        src,
                        "--coverage-from",
                        ref,
                        "--notice",
                        notice,
                        "--grid",
                        "native",
                        "-o",
                        out,
                    )
                    self.assertEqual(stats["verified"], 2)
                    pack = Pack(out.read_bytes())
                    self.assertEqual(pack.grid, 1000)
                    self.assertEqual(pack.glyph(0x20001).contours[0][1][2], tag)
                    self.assertNotIn(str(root), pack.metadata)
                    meta = json.loads(pack.metadata)
                    self.assertEqual(meta["notice"], notice.read_text(encoding="utf-8"))
                    self.assertEqual(
                        meta["source_sha256"], hashlib.sha256(src.read_bytes()).hexdigest()
                    )
                    self.assertEqual(self.run_json("verify", out)["verified"], 2)
                    for renderer in ("mtfont", "freetype"):
                        proof = root / "proof.html"
                        data = self.run_json(
                            "compare",
                            out,
                            src,
                            "--sizes",
                            "21,56",
                            "--renderer",
                            renderer,
                            "-o",
                            proof,
                        )
                        self.assertIn("U+20001", proof.read_text(encoding="utf-8"))
                        for row in data["sizes"].values():
                            self.assertEqual(row["blank"], 1)
                            self.assertEqual(row["lost_ink"], 0)
                            self.assertLessEqual(
                                row["ink_error"]["max"], 0 if renderer == "freetype" else 0.035
                            )
                    self.assertEqual([p.read_bytes() for p in files], before)

    def test_default_and_explicit_compact_builds_match(self):
        with tempfile.TemporaryDirectory() as temp:
            for suffix in (".ttf", ".otf"):
                src = Path(temp) / ("geometry" + suffix)
                synthetic_file(src)
                expected = None
                for flags in ([], ["--compact"]):
                    with self.subTest(source=suffix, flags=flags):
                        out = src.with_suffix(".mtf")
                        built = self.run_json("build", src, "--grid", "native", *flags, "-o", out)
                        inspected = self.run_json("inspect", out)
                        verified = self.run_json("verify", out)
                        for stats in (built, inspected, verified):
                            self.assertEqual((stats["format"], stats["characters"]), ("MTF2", 2))
                        self.assertEqual(verified["verified"], 2)
                        raw = out.read_bytes()
                        self.assertEqual(raw[:4], b"MTF2")
                        if expected is None:
                            expected = raw
                        else:
                            self.assertEqual(raw, expected)

    def test_unavailable_codepoint_keeps_existing_pack(self):
        with tempfile.TemporaryDirectory() as temp:
            src, ref, dest = [Path(temp) / name for name in ("a.ttf", "b.ttf", "out.mtf")]
            synthetic_file(src)
            synthetic_file(ref, code=0x20002)
            dest.write_bytes(b"preserve")
            err = io.StringIO()
            with self.assertRaises(SystemExit), contextlib.redirect_stderr(err):
                main(list(map(str, ["build", src, "--coverage-from", ref, "-o", dest])))
            self.assertIn("U+20002", err.getvalue())
            self.assertEqual(dest.read_bytes(), b"preserve")

    def test_fit_ranges_only_fits_selected_glyph(self):
        def points(pack, cp):
            return [pt for contour in pack.glyph(cp).contours for pt in contour]

        def bounds(pack, cp):
            pts = points(pack, cp)
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            return min(xs), min(ys), max(xs), max(ys)

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            src = root / "chain.ttf"
            synthetic_file(src, code=0x4E00, chain=True)
            packs = {}
            for label, flags in [
                ("default", []),
                ("optimize", ["--optimize"]),
                ("fit", ["--fit-ranges", "U+4E00-U+9FFF"]),
            ]:
                out = root / (label + ".mtf")
                stats = self.run_json("build", src, "--grid", "320", *flags, "-o", out)
                self.assertEqual(stats["format"], "MTF2")
                self.assertEqual(stats["characters"], 3)
                self.assertEqual(self.run_json("verify", out)["verified"], 3)
                self.assertEqual(self.run_json("inspect", out)["characters"], 3)
                packs[label] = Pack(out.read_bytes())

            for label, pack in packs.items():
                self.assertEqual(list(pack.codes()), [32, 65, 0x4E00])
                meta = json.loads(pack.metadata)
                self.assertEqual("fit_ranges" in meta, label == "fit")
                if label == "fit":
                    self.assertEqual(meta["fit_ranges"], "U+4E00")

            base, fitted = packs["default"], packs["fit"]
            self.assertEqual(fitted.glyph(0x4E00).advance, base.glyph(0x4E00).advance)
            self.assertLess(len(points(fitted, 0x4E00)), len(points(base, 0x4E00)))
            self.assertEqual(bounds(fitted, 0x4E00), bounds(base, 0x4E00))
            for cp in base.codes():
                self.assertEqual(packs["optimize"].glyph(cp), base.glyph(cp))
                if cp != 0x4E00:
                    self.assertEqual(fitted.glyph(cp), base.glyph(cp))
