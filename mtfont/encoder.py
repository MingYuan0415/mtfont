"""Train contour predictors and build an independently addressable font pack."""

from collections import Counter
from struct import pack
from zlib import crc32

from .ans import Encoder, cdf, guide
from .blocks import indexed_blocks
from .components import stream_order, train_components
from .model import (
    CDF,
    DIRECT_MODE,
    HEADER,
    MAX_TEMPLATES,
    MODELS,
    RANGE,
    Contour,
    Glyph,
    Metrics,
    quantize,
)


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


def _count(count):
    return min(count, 63)


def _rank(rank):
    return (rank + 1).bit_length() - 1


def _models(glyphs, rows, predictors, ranks):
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
                counts[mode + 1][min(z >> max(0, mode - DIRECT_MODE), 63)] += 1
    return [cdf(row if any(row) else [1] + [0] * 63) for row in counts]


def _pack_glyph(advance, default, start, end, rows, predictors, ranks, tables):
    stream = Encoder()
    for i in reversed(range(start, end)):
        rank = ranks[i]
        p = predictors[rank]
        for mode, guess, v in zip(reversed(p.modes), reversed(p.center), reversed(rows[i])):
            if mode == 0 or mode == 15:
                continue
            d = v - guess
            z = (d << 1) ^ (d >> 31)
            shift = max(0, mode - DIRECT_MODE)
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
    data = bytearray(stream.finish())
    if advance != default:
        data[1] |= 0x80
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
    compact=True,
    optimize=False,
    fit_codes=(),
) -> bytes:
    """Optionally search for smaller templates or fit selected outlines."""
    data, _ = build_pack(
        metrics,
        glyphs,
        grid=grid,
        target=target,
        metadata=metadata,
        compact=compact,
        optimize=optimize,
        fit_codes=fit_codes,
    )
    return data


def build_pack(
    metrics, glyphs, *, grid, target, metadata, compact=True, optimize=False, fit_codes=()
):
    """Return the pack and the fitted geometry for independent C verification."""
    if not compact:
        raise ValueError("only MTF2 output is supported")
    metrics.check()
    if not glyphs or not 16 <= grid <= 16384 or target < 2:
        raise ValueError("expected glyphs, grid in 16..16384 and cluster target >= 2")
    codes = sorted(glyphs)
    ranges = b"".join(_ranges(codes))
    default = Counter(glyphs[cp].advance for cp in codes).most_common(1)[0][0]
    plan = None
    fit_codes = set(fit_codes).intersection(codes)
    if optimize or fit_codes:
        from .optimizer import Geometry, optimize_groups

        plan = Geometry(glyphs, codes, metrics.units, grid, fit_codes)

    info, rows, tags = [], [], []
    for i, cp in enumerate(codes):
        if plan is None:
            glyph = quantize(glyphs[cp], metrics.units, grid)
        else:
            glyph = plan.glyph(i, glyphs[cp].advance)
        try:
            glyph.check()
        except ValueError as exc:
            raise ValueError(f"U+{cp:04X}: {exc}") from exc
        info.append((glyph.advance, len(glyph.contours)))
        for contour in glyph.contours:
            kind, row = _features(contour)
            tags.append(kind)
            rows.append(row)
    groups = train_components(info, tags, rows, target)
    del rows
    if plan is not None and groups:
        optimized = optimize_groups(groups, tags, plan)
        data = _serialize(metrics, grid, metadata, ranges, default, info, optimized)
        if fit_codes:
            return data, plan
        # Rank and stream estimates can overcharge rare patterns. Keep the
        # original encoding when the optimized cover costs more actual bytes.
        original = _serialize(metrics, grid, metadata, ranges, default, info, groups)
        return min((original, data), key=len), None
    return _serialize(metrics, grid, metadata, ranges, default, info, groups), None


def _serialize(metrics, grid, metadata, ranges, default, info, groups):
    info, rows, predictors, ranks = stream_order(info, groups)
    if len(predictors) > MAX_TEMPLATES:
        raise ValueError("too many component predictors")
    tables = _models(info, rows, predictors, ranks)
    table_bytes = b"".join(CDF.pack(*row) for row in tables)
    table_bytes += b"".join(guide(row) for row in tables)
    pi, shapes = _indexed(p.serialize() for p in predictors)

    def records():
        start = 0
        for advance, count in info:
            yield _pack_glyph(
                advance, default, start, start + count, rows, predictors, ranks, tables
            )
            start += count

    gi, data = indexed_blocks(records())
    result = bytearray(HEADER.size)
    offsets = []
    for section in (ranges, table_bytes, pi, gi, shapes, data, metadata.encode("utf-8")):
        offsets.append(len(result))
        result.extend(section)
    HEADER.pack_into(
        result,
        0,
        b"MTF2",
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
