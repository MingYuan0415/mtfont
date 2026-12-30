import os
import unittest
from zlib import crc32

from mtfont.decoder import Pack
from mtfont.encoder import encode
from mtfont.model import CDF, HEADER, RANGE, Glyph, Metrics
from mtfont.native import NativePack

METRICS = Metrics(256, 200, -50, 0)
A = Glyph(200, (((0, 0, 1), (32, 0, 1), (8, 40, 1)),))
EMPTY = Glyph(200, ())


def recrc(data):
    b = bytearray(data)
    b[8:12] = crc32(bytes(b[12:])).to_bytes(4, "little")
    return bytes(b)


def patch(data, off, piece):
    if isinstance(piece, int):
        piece = bytes([piece])
    b = bytearray(data)
    b[off : off + len(piece)] = piece
    return recrc(b)


def check(test, cls, data, cp, decode):
    try:
        obj = cls(data)
    except ValueError:
        return
    with test.assertRaises(ValueError):
        getattr(obj, decode)(cp)


class InvalidPackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        raw = encode(METRICS, {65: A, 67: EMPTY})
        cls.raw = raw
        ro, co, pi, gi, shapes, records, meta = HEADER.unpack_from(raw)[-7:]
        # Both glyphs fit in one narrow block. Skip its length table and A.
        assert records + 2 + raw[records] + raw[records + 1] == meta
        cpos = records + 2 + raw[records]
        tlen = raw[shapes]
        assert tlen < 255
        cases = []

        def add(name, data, cp=65):
            cases.append((name, data, cp))

        add("truncated header", recrc(raw[: HEADER.size - 1]))
        bad = bytearray(raw)
        bad[8] ^= 1
        add("crc mismatch", bytes(bad))
        for name, off in (
            ("huge count", 24),
            ("huge range count", 28),
            ("huge template count", 32),
        ):
            add(name, patch(raw, off, (0xFFFFFFFF).to_bytes(4, "little")))
        add("unordered ranges", patch(raw, ro + 12, raw[ro : ro + 8]))
        add("wrong base", patch(raw, ro + 20, bytes(4)))
        d800 = (0xD800).to_bytes(4, "little")
        add("surrogate range", patch(raw, ro + 12, d800 + d800))
        add("bad cdf", patch(raw, co, (1).to_bytes(2, "little")))
        add("non-increasing glyph offsets", patch(raw, gi + 3, b"\0\0\0"))
        add("non-increasing template offsets", patch(raw, pi + 3, bytes(3)))
        add("unpaired cubic tag", patch(raw, shapes + 1, raw[shapes + 1] ^ 12))
        add("template tag 3", patch(raw, shapes + 1, raw[shapes + 1] | 3))
        add("wrong template length", patch(raw, shapes, tlen + 1))
        add("invalid initial prefix", patch(raw, cpos, (127).to_bytes(2, "little")), 67)
        prefix = int.from_bytes(raw[cpos : cpos + 2], "little")
        add("truncated advance flag", patch(raw, cpos, (prefix | 0x8000).to_bytes(2, "little")), 67)
        cls.cases = cases

    def test_default_roundtrip(self):
        pack = Pack(self.raw)
        self.assertEqual(pack.format, "MTF2")
        self.assertEqual(pack.glyph(65), A)
        self.assertEqual(pack.glyph(67), EMPTY)
        if os.environ.get("MTFONT_HOST_LIB"):
            native = NativePack(self.raw)
            self.assertEqual(native.outline(65).glyph(), A)
            self.assertEqual(native.outline(67).glyph(), EMPTY)

    def test_non_mtf2_rejected_at_open(self):
        # A valid MTF1 space with no contours. Changing the magic on an
        # MTF2 pack alone would also fail the old reader's layout checks.
        header = HEADER.pack(
            b"MTF1", 2168, 0, 256, 256, 200, -50, 0, 200, 1, 1, 0,
            64, 76, 2156, 2159, 2165, 2165, 2168,
        )
        tables = CDF.pack(0, *([4096] * 64)) * 16
        offsets_and_space = bytes.fromhex("00 00 00 00 00 00 03 00 00 00 10 00")
        legacy = recrc(header + RANGE.pack(32, 32, 0) + tables + offsets_and_space)
        readers = (Pack, NativePack) if os.environ.get("MTFONT_HOST_LIB") else (Pack,)
        for data in (legacy, patch(self.raw, 0, b"MTF1"), patch(self.raw, 0, b"MTF9")):
            for reader in readers:
                with self.subTest(magic=data[:4], reader=reader), self.assertRaises(ValueError):
                    reader(data)

    def test_python_rejections(self):
        for name, data, cp in self.cases:
            with self.subTest(name):
                check(self, Pack, data, cp, "glyph")

    @unittest.skipUnless("MTFONT_HOST_LIB" in os.environ, "MTFONT_HOST_LIB not set")
    def test_native_rejections(self):
        for name, data, cp in self.cases:
            with self.subTest(name):
                check(self, NativePack, data, cp, "outline")


class CompactRecordTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # One constant point, one component rank and one two-byte rANS state.
        cls.raw = encode(METRICS, {65: Glyph(200, (((1, 2, 1),),))}, compact=True)
        _, cls.co, cls.pi, cls.gi, cls.shapes, cls.records, _ = HEADER.unpack_from(cls.raw)[-7:]
        assert cls.raw[cls.shapes :] == bytes.fromhex("01 01 ff 41 42 02 00 10")

    def template(self, text):
        # Change one template without changing any entropy symbols. Rebuild all
        # affected offsets and the CRC, so each malformed case reaches its parser.
        body = bytes.fromhex(text)
        data = bytearray(self.raw[: self.shapes] + body + self.raw[self.records :])
        data[self.pi + 3 : self.gi] = len(body).to_bytes(3, "little")
        for pos, value in [(4, len(data)), (56, self.shapes + len(body)), (60, len(data))]:
            data[pos : pos + 4] = value.to_bytes(4, "little")
        return recrc(data)

    def test_anchors_across_contours(self):
        data = self.template("01 01 ff 41 42 01 01 ff e0 43 e0 44")
        expected = Glyph(200, (((1, 2, 1),), ((4, 6, 1),)))
        self.assertEqual(Pack(data).glyph(65), expected)
        if os.environ.get("MTFONT_HOST_LIB"):
            self.assertEqual(NativePack(data).outline(65).glyph(), expected)

    def test_invalid_compact_metadata(self):
        for label, offset, value in [
            ("wrong bucket", self.co + 16 * 130, 2),
            ("invalid symbol", self.pi - 1, 64),
            ("bad block terminator", self.gi + 3, 2),
            ("inconsistent length", self.records, 1),
            ("inconsistent wide length", self.records, 0),
        ]:
            data = patch(self.raw, offset, value)
            for reader in (Pack, NativePack) if os.environ.get("MTFONT_HOST_LIB") else (Pack,):
                with self.subTest(label=label, reader=reader), self.assertRaises(ValueError):
                    reader(data)

    def test_invalid_compact_programs(self):
        cases = {
            "future point": "01 01 ff e0 41 42",
            "repeated anchor": "01 01 ff df df 41 42",
            "truncated anchor": "01 01 0f df",
            "truncated medium": "01 01 0f fe",
            "truncated signed": "01 01 0f ff 41",
            "incomplete length": "ff 01",
            "illegal tag": "01 03 ff 41 42",
            "unpaired cubic": "01 02 ff 41 42",
            "too many points": "ff 01 04",
            "too many contours": "01 01 00 " * 256,
        }
        invalid = {name: self.template(text) for name, text in cases.items()}
        for name, head in [
            ("short initial prefix", b"\x7f\x00"),
            ("truncated initial state", b"\x80\x00"),
            ("truncated advance", b"\x00\x90"),
            ("wrong final state", b"\x01\x10"),
        ]:
            invalid[name] = patch(self.raw, self.records + 1, head)
        for label, data in invalid.items():
            with self.subTest(label=label):
                check(self, Pack, data, 65, "glyph")
                if os.environ.get("MTFONT_HOST_LIB"):
                    check(self, NativePack, data, 65, "outline")
