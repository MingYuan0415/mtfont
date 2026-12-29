"""Reference decoder. Untrusted lengths are checked before indexing a section."""

from bisect import bisect_right
from struct import unpack_from
from zlib import crc32

from .ans import TOTAL, Decoder
from .model import (
    CDF,
    HEADER,
    MAX_CONTOURS,
    MAX_POINTS,
    MAX_TEMPLATES,
    MODELS,
    RANGE,
    Glyph,
    Metrics,
)


def _predictor(data):
    if len(data) < 2:
        raise ValueError("truncated template")
    n = int.from_bytes(data[:2], "little")
    if n > MAX_POINTS:
        raise ValueError("oversized template")
    pos = 2 + (n + 3) // 4
    if pos > len(data):
        raise ValueError("truncated template tags")
    tags = tuple((data[2 + i // 4] >> (2 * (i % 4))) & 3 for i in range(n))
    values = []
    for _ in range(n or 2):
        if pos == len(data):
            raise ValueError("truncated modes")
        mode = data[pos]
        pos += 1
        for m in (mode & 15, mode >> 4):
            v = 0
            if m:
                if pos == len(data):
                    raise ValueError("truncated prediction")
                v = data[pos]
                pos += 1
                if v == 128:
                    if pos + 2 > len(data):
                        raise ValueError("truncated long prediction")
                    (v,) = unpack_from("<h", data, pos)
                    pos += 2
                elif v > 128:
                    v -= 256
            values.append((m, v))
    if pos != len(data) or 3 in tags:
        raise ValueError("incorrect template encoding")
    return tags, values


def _offsets(data, length):
    offsets = [int.from_bytes(data[i : i + 3], "little") for i in range(0, len(data), 3)]
    if (
        offsets[0] != 0
        or offsets[-1] != length
        or any(a >= b for a, b in zip(offsets, offsets[1:]))
    ):
        raise ValueError("invalid record offsets")
    return offsets


class Pack:
    def __init__(self, data: bytes):
        if len(data) < HEADER.size:
            raise ValueError("truncated header")
        (
            magic,
            size,
            checksum,
            units,
            self.grid,
            ascent,
            descent,
            gap,
            self.default,
            self.count,
            nr,
            nt,
            ro,
            co,
            pi,
            gi,
            shapes,
            records,
            meta,
        ) = HEADER.unpack_from(data)
        if magic != b"MTF1" or size != len(data):
            raise ValueError("not an MTF1 pack or inconsistent file length")
        data = memoryview(data)
        if checksum != crc32(data[12:]):
            raise ValueError("CRC mismatch")
        self.metrics = Metrics(units, ascent, descent, gap)
        self.metrics.check()
        if (
            not 16 <= self.grid <= 16384
            or not 0 < nr <= self.count <= 0x110000
            or nt > MAX_TEMPLATES
            or ro != HEADER.size
            or co != ro + nr * RANGE.size
            or pi != co + MODELS * CDF.size
            or gi != pi + (nt + 1) * 3
            or shapes != gi + (self.count + 1) * 3
            or not shapes <= records <= meta <= size
        ):
            raise ValueError("invalid section layout")
        self.ranges = list(RANGE.iter_unpack(data[ro:co]))
        prev, next_id = -1, 0
        for start, end, base in self.ranges:
            if (
                not prev < start <= end <= 0x10FFFF
                or base != next_id
                or start <= 0xDFFF
                and end >= 0xD800
            ):
                raise ValueError("invalid range")
            next_id += end - start + 1
            prev = end
        if next_id != self.count:
            raise ValueError("inconsistent character count")
        self.tables = list(CDF.iter_unpack(data[co:pi]))
        for t in self.tables:
            if t[0] or t[-1] != TOTAL or tuple(sorted(t)) != t:
                raise ValueError("invalid frequency model")
        po = _offsets(data[pi:gi], records - shapes)
        self.templates = [_predictor(data[shapes + a : shapes + b]) for a, b in zip(po, po[1:])]
        self.index = _offsets(data[gi:shapes], meta - records)
        self.data = data[records:meta]
        self.metadata = bytes(data[meta:]).decode("utf-8")
        self.sizes = dict(
            index=shapes, templates=records - shapes, glyphs=meta - records, metadata=size - meta
        )

    def codes(self):
        for start, end, _ in self.ranges:
            yield from range(start, end + 1)

    def lookup(self, cp):
        i = bisect_right(self.ranges, (cp, 0x110000)) - 1
        start, end, base = self.ranges[i]
        if not start <= cp <= end:
            raise KeyError(cp)
        return base + cp - start

    def glyph(self, cp):
        i = self.lookup(cp)
        data = bytearray(self.data[self.index[i] : self.index[i + 1]])
        if len(data) < 3:
            raise ValueError("truncated glyph")
        advance = self.default
        if data[2] & 0x10:
            data[2] ^= 0x10
            advance = int.from_bytes(data[-2:], "little")
            del data[-2:]
        stream = Decoder(data)
        n = stream.symbol(self.tables[0])
        if n == 63:
            n = stream.bits(8)
        if n > MAX_CONTOURS:
            raise ValueError("too many contours")
        contours = []
        count = 0
        for _ in range(n):
            width = stream.symbol(self.tables[1])
            if width > 20:
                raise ValueError("template rank overflow")
            rest = stream.bits(min(width, 12))
            if width > 12:
                rest |= stream.bits(width - 12) << 12
            rank = (1 << width) + rest - 1
            if rank >= len(self.templates):
                raise ValueError("unknown template")
            tags, values = self.templates[rank]
            count += len(tags) or 4
            if count > MAX_POINTS:
                raise ValueError("too many points")
            v = []
            for mode, guess in values:
                if 0 < mode < 15:
                    z = stream.symbol(self.tables[mode + 1])
                    if z == 63:
                        z = stream.bits(9) | (stream.bits(8) << 9)
                    elif mode > 6:
                        z = (z << (mode - 6)) | stream.bits(mode - 6)
                    guess += (z >> 1) ^ -(z & 1)
                v.append(guess)
            if not tags:
                x, y, dx, dy = v
                contours.append(((x, y, 1), (x + dx, y, 1), (x + dx, y + dy, 1), (x, y + dy, 1)))
            else:
                x = y = 0
                points = []
                for j, tag in enumerate(tags):
                    x += v[2 * j]
                    y += v[2 * j + 1]
                    points.append((x, y, tag))
                contours.append(tuple(points))
        stream.finish()
        glyph = Glyph(advance, tuple(contours))
        glyph.check()
        return glyph
