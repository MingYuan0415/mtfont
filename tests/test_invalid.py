import os
import unittest
from zlib import crc32

from mtfont.decoder import Pack
from mtfont.encoder import encode
from mtfont.model import HEADER, Glyph, Metrics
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
        pack = Pack(raw)
        assert pack.glyph(65) == A and pack.glyph(67) == EMPTY
        (_, _, _, _, _, _, _, _, _, count, nr, nt, ro, co, pi, gi, shapes, records, meta) = (
            HEADER.unpack_from(raw)
        )
        offs = [
            int.from_bytes(raw[gi + 3 * i : gi + 3 * i + 3], "little") for i in range(count + 1)
        ]
        cpos = records + offs[1]
        assert offs[2] - offs[1] == 3
        tlen = int.from_bytes(raw[shapes : shapes + 2], "little")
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
        add("unpaired cubic tag", patch(raw, shapes + 2, raw[shapes + 2] ^ 12))
        add("template tag 3", patch(raw, shapes + 2, raw[shapes + 2] | 3))
        add("wrong template length", patch(raw, shapes, (tlen + 1).to_bytes(2, "little")))
        add("reserved state high bit", patch(raw, cpos + 2, raw[cpos + 2] | 0x80), 67)
        add("truncated advance flag", patch(raw, cpos + 2, raw[cpos + 2] | 0x10), 67)
        cls.cases = cases

    def test_python_rejections(self):
        for name, data, cp in self.cases:
            with self.subTest(name):
                check(self, Pack, data, cp, "glyph")

    @unittest.skipUnless("MTFONT_HOST_LIB" in os.environ, "MTFONT_HOST_LIB not set")
    def test_native_rejections(self):
        for name, data, cp in self.cases:
            with self.subTest(name):
                check(self, NativePack, data, cp, "outline")
