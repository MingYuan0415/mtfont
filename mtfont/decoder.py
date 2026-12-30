"""Reference decoder. Untrusted lengths are checked before indexing a section."""

import itertools
from bisect import bisect_right
from zlib import crc32

from .ans import TOTAL, Decoder, guide
from .blocks import BLOCK_SIZE, block_spans
from .model import (
    ANCHOR_FIRST,
    CDF,
    COMPACT_DIRECT,
    HEADER,
    LEGACY_DIRECT,
    MAX_CONTOURS,
    MAX_POINTS,
    MAX_TEMPLATES,
    MEDIUM,
    MEDIUM_MIN,
    MODELS,
    RANGE,
    SHORT_MIN,
    WIDE,
    Glyph,
    Metrics,
)


def _predictor(data, compact):
    pos = points = 0
    contours = []

    def byte():
        nonlocal pos
        if pos >= len(data):
            raise ValueError("truncated template")
        pos += 1
        return data[pos - 1]

    while pos < len(data):
        n = byte() if compact else 255
        if n == 255:
            n = byte() | byte() << 8
        if points + (n or 4) > MAX_POINTS or len(contours) >= MAX_CONTOURS:
            raise ValueError("oversized template")
        packed = bytes(byte() for _ in range((n + 3) // 4))
        tags = tuple((packed[i // 4] >> (2 * (i % 4))) & 3 for i in range(n))
        if 3 in tags:
            raise ValueError("invalid template tag")
        values = []
        for i in range(n or 2):
            mode = byte()
            for m in (mode & 15, mode >> 4):
                anchor, v = -1, 0
                if m:
                    v = byte()
                    if compact and ANCHOR_FIRST <= v < MEDIUM:
                        anchor = v - ANCHOR_FIRST
                        v = byte()
                        if anchor > points + i or ANCHOR_FIRST <= v < MEDIUM:
                            raise ValueError("invalid coordinate anchor")
                    if v == (WIDE if compact else 128):
                        v = byte() | byte() << 8
                        if v >= 32768:
                            v -= 65536
                    elif compact:
                        v = MEDIUM_MIN + byte() if v == MEDIUM else v + SHORT_MIN
                    elif v > 128:
                        v -= 256
                values.append((m, v, anchor))
        contours.append((tags, values))
        points += n or 4
        if not compact and pos != len(data):
            raise ValueError("incorrect template encoding")
    return contours


def _component(template, stream, tables, direct):
    """Resolve anchors against this component only. Point zero is the origin."""
    points = [(0, 0)]
    for tags, values in template:
        start = len(points)
        xy = [0, 0]
        for j, (mode, guess, anchor) in enumerate(values):
            axis = j & 1
            if anchor >= 0:
                xy[axis] = points[anchor][axis]
            if 0 < mode < 15:
                z = stream.symbol(tables[mode + 1])
                if z == 63:
                    z = stream.bits(9) | (stream.bits(8) << 9)
                elif mode > direct:
                    z = (z << (mode - direct)) | stream.bits(mode - direct)
                guess += (z >> 1) ^ -(z & 1)
            xy[axis] += guess
            if axis:
                points.append(tuple(xy))
        if not tags:
            (x, y), (u, v) = points[start:]
            points[start:] = [(x, y), (u, y), (u, v), (x, v)]
            tags = (1,) * 4
        yield tuple((x, y, tag) for (x, y), tag in zip(points[start:], tags))


def _offsets(data, length):
    offsets = [int.from_bytes(data[i : i + 3], "little") for i in range(0, len(data), 3)]
    if (
        offsets[0] != 0
        or offsets[-1] != length
        or any(a >= b for a, b in itertools.pairwise(offsets))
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
        if magic not in (b"MTF1", b"MTF2") or size != len(data):
            raise ValueError("not an MTFont pack or inconsistent file length")
        self.format = magic.decode("ascii")
        compact = magic == b"MTF2"
        self.direct = COMPACT_DIRECT if compact else LEGACY_DIRECT
        blocks = (self.count + BLOCK_SIZE - 1) // BLOCK_SIZE if compact else self.count
        cdf_end = co + MODELS * CDF.size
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
            or pi != cdf_end + (128 * MODELS if compact else 0)
            or gi != pi + (nt + 1) * 3
            or shapes != gi + (blocks + 1) * 3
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
        self.tables = list(CDF.iter_unpack(data[co:cdf_end]))
        for t in self.tables:
            if t[0] or t[-1] != TOTAL or tuple(sorted(t)) != t:
                raise ValueError("invalid frequency model")
        if compact and data[cdf_end:pi] != b"".join(guide(t) for t in self.tables):
            raise ValueError("invalid frequency guide")
        po = _offsets(data[pi:gi], records - shapes)
        self.templates = [
            _predictor(data[shapes + a : shapes + b], compact)
            for a, b in itertools.pairwise(po)
        ]
        self.data = data[records:meta]
        if compact:
            self.spans = block_spans(data[gi:shapes], self.data, self.count)
        else:
            self.index = _offsets(data[gi:shapes], meta - records)
            self.spans = list(zip(self.index, self.index[1:]))
        self.metadata = bytes(data[meta:]).decode("utf-8")
        self.sizes = {
            "index": shapes,
            "templates": records - shapes,
            "glyphs": meta - records,
            "metadata": size - meta,
        }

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
        start, end = self.spans[i]
        data = bytearray(self.data[start:end])
        compact = self.format == "MTF2"
        pos, flag = (1, 0x80) if compact else (2, 0x10)
        if len(data) <= pos:
            raise ValueError("truncated glyph")
        advance = self.default
        if data[pos] & flag:
            data[pos] ^= flag
            advance = int.from_bytes(data[-2:], "little")
            del data[-2:]
        stream = Decoder(data, compact=compact)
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
            for contour in _component(self.templates[rank], stream, self.tables, self.direct):
                count += len(contour)
                if count > MAX_POINTS or len(contours) >= MAX_CONTOURS:
                    raise ValueError("too many points or contours")
                contours.append(contour)
        stream.finish()
        glyph = Glyph(advance, tuple(contours))
        glyph.check()
        return glyph
