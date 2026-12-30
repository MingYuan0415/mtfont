"""Train contour predictors and build an independently addressable font pack."""

from collections import Counter, defaultdict
from struct import pack
from zlib import crc32

import numpy as np

from .ans import Encoder, cdf, guide
from .blocks import indexed_blocks
from .components import train_components
from .model import (
    CDF,
    COMPACT_DIRECT,
    HEADER,
    LEGACY_DIRECT,
    MAX_TEMPLATES,
    MODELS,
    RANGE,
    Contour,
    Glyph,
    Metrics,
    quantize,
)
from .predictors import predictor, refine


def _features(contour: Contour) -> tuple[bytes, list[int]]:
    """Keep winding and point order. A rectangle needs just origin and two edges."""
    if len(contour) == 4 and all(p[2] == 1 for p in contour):
        (x, y, _), (u, v, _), (p, q, _), (s, t, _) = contour
        if y == v and p == u and q == t and s == x:
            return b"", [x, y, u - x, q - y]
    x, y, _ = contour[0]
    row = [x, y]
    for u, v, _ in contour[1:]:
        row.extend((u - x, v - y))
        x, y = u, v
    return bytes(p[2] for p in contour), row


def _train(groups, total, target):
    clusters = []
    for tags, samples in groups.items():
        rows = np.asarray([row for _, row in samples], dtype=np.int32)
        for indices in refine(rows, target):
            pred = predictor((tags,), rows[indices])
            clusters.append((pred, [samples[i][0] for i in indices]))
    if len(clusters) > MAX_TEMPLATES:
        raise ValueError("too many contour predictors")
    # Frequent shapes get shorter ranks in the entropy stream.
    clusters.sort(key=lambda item: -len(item[1]))
    ranks = [0] * total
    for rank, (_, ids) in enumerate(clusters):
        for i in ids:
            ranks[i] = rank
    return [p for p, _ in clusters], ranks


def _count(count):
    return min(count, 63)


def _rank(rank):
    return (rank + 1).bit_length() - 1


def _models(glyphs, rows, predictors, ranks, direct):
    counts = [[0] * 64 for _ in range(MODELS)]
    for _, n in glyphs:
        counts[0][_count(n)] += 1
    for row, rank in zip(rows, ranks):
        counts[1][_rank(rank)] += 1
        p = predictors[rank]
        for mode, guess, v in zip(p.modes, p.center, row):
            if 0 < mode < 15:
                d = v - guess
                z = (d << 1) ^ (d >> 31)
                counts[mode + 1][min(z >> max(0, mode - direct), 63)] += 1
    return [cdf(row if any(row) else [1] + [0] * 63) for row in counts]


def _pack_glyph(advance, default, start, end, rows, predictors, ranks, tables, compact):
    direct = COMPACT_DIRECT if compact else LEGACY_DIRECT
    stream = Encoder()
    for i in reversed(range(start, end)):
        rank = ranks[i]
        p = predictors[rank]
        for mode, guess, v in zip(reversed(p.modes), reversed(p.center), reversed(rows[i])):
            if mode == 0 or mode == 15:
                continue
            d = v - guess
            z = (d << 1) ^ (d >> 31)
            shift = max(0, mode - direct)
            high = z >> shift
            if high >= 63:
                stream.bits(8, z >> 9)
                stream.bits(9, z & 511)
                high = 63
            elif shift:
                stream.bits(shift, z & ((1 << shift) - 1))
            stream.symbol(tables[mode + 1], high)
        width = _rank(rank)
        rest = rank + 1 - (1 << width)
        if width > 12:
            stream.bits(width - 12, rest >> 12)
        stream.bits(min(width, 12), rest & 4095)
        stream.symbol(tables[1], width)
    n = end - start
    if n >= 63:
        stream.bits(8, n)
    stream.symbol(tables[0], _count(n))
    data = bytearray(stream.finish(compact=compact))
    if advance != default:
        if compact:
            data[1] |= 0x80
        else:
            data[2] |= 0x10
        data.extend(pack("<H", advance))
    return data


def _indexed(records):
    indexes = bytearray()
    buf = bytearray()
    for record in records:
        indexes.extend(len(buf).to_bytes(3, "little"))
        buf.extend(record)
        if len(buf) >= 1 << 24:
            raise ValueError("MTFont section exceeds 24-bit offset limit")
    indexes.extend(len(buf).to_bytes(3, "little"))
    return indexes, buf


def _ranges(codes):
    start = prev = codes[0]
    first = 0
    for i, cp in enumerate(codes):
        if cp < 0 or cp > 0x10FFFF or 0xD800 <= cp <= 0xDFFF:
            raise ValueError("invalid Unicode scalar")
        if cp > prev + 1:
            yield RANGE.pack(start, prev, first)
            start, first = cp, i
        prev = cp
    yield RANGE.pack(start, prev, first)


def encode(
    metrics: Metrics,
    glyphs: dict[int, Glyph],
    *,
    grid=256,
    target=48,
    metadata="",
    compact=False,
) -> bytes:
    """Return a reproducible pack. No global state, input order or timestamps."""
    metrics.check()
    if not glyphs or not 16 <= grid <= 16384 or target < 2:
        raise ValueError("expected glyphs, grid in 16..16384 and cluster target >= 2")
    codes = sorted(glyphs)
    ranges = b"".join(_ranges(codes))
    default = Counter(glyphs[cp].advance for cp in codes).most_common(1)[0][0]
    groups = defaultdict(list)
    info, rows, tags = [], [], []
    for cp in codes:
        glyph = quantize(glyphs[cp], metrics.units, grid)
        try:
            glyph.check()
        except ValueError as exc:
            raise ValueError(f"U+{cp:04X}: {exc}") from exc
        info.append((glyph.advance, len(glyph.contours)))
        for contour in glyph.contours:
            kind, row = _features(contour)
            if compact:
                tags.append(kind)
            else:
                groups[kind].append((len(rows), row))
            rows.append(row)
    if compact:
        info, rows, predictors, ranks = train_components(info, tags, rows, target)
        if len(predictors) > MAX_TEMPLATES:
            raise ValueError("too many component predictors")
    else:
        predictors, ranks = _train(groups, len(rows), target)
    del groups
    direct = COMPACT_DIRECT if compact else LEGACY_DIRECT
    tables = _models(info, rows, predictors, ranks, direct)
    table_bytes = b"".join(CDF.pack(*row) for row in tables)
    if compact:
        table_bytes += b"".join(guide(row) for row in tables)
    pi, shapes = _indexed(p.serialize() for p in predictors)

    def records():
        start = 0
        for advance, count in info:
            yield _pack_glyph(
                advance, default, start, start + count, rows, predictors, ranks, tables, compact
            )
            start += count

    gi, data = indexed_blocks(records()) if compact else _indexed(records())
    result = bytearray(HEADER.size)
    offsets = []
    for section in (ranges, table_bytes, pi, gi, shapes, data, metadata.encode("utf-8")):
        offsets.append(len(result))
        result.extend(section)
    HEADER.pack_into(
        result,
        0,
        b"MTF2" if compact else b"MTF1",
        len(result),
        0,
        metrics.units,
        grid,
        metrics.ascent,
        metrics.descent,
        metrics.line_gap,
        default,
        len(info),
        len(ranges) // RANGE.size,
        len(predictors),
        *offsets,
    )
    result[8:12] = pack("<I", crc32(memoryview(result)[12:]))
    return bytes(result)
