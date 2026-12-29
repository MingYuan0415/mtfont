"""Train contour predictors and build an independently addressable MTF1 pack."""

from collections import Counter, defaultdict
from dataclasses import dataclass
from struct import pack
from zlib import crc32

import numpy as np
from scipy.spatial import cKDTree

from .ans import Encoder, cdf
from .model import (
    CDF,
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


def _clusters(rows, indices, target):
    """Split along the most variable dimension, favoring shape over position."""
    pending = [indices]
    while pending:
        indices = pending.pop()
        if len(indices) >= 2 * target:
            values = rows[indices]
            scores = values.var(axis=0)
            scores[:2] /= 144
            axis = int(scores.argmax())
            if scores[axis] > 1:
                column = values[:, axis]
                mid = len(column) // 2
                pivot = np.partition(column, mid)[mid]
                left = column < pivot
                if not left.any():
                    left = column == pivot
                pending.extend((indices[~left], indices[left]))
                continue
        yield indices


@dataclass(slots=True)
class Predictor:
    tags: bytes
    center: list[int]
    modes: list[int]

    def serialize(self):
        out = bytearray(pack("<H", len(self.tags)))
        for start in range(0, len(self.tags), 4):
            out.append(sum(t << (2 * i) for i, t in enumerate(self.tags[start : start + 4])))
        for j in range(0, len(self.modes), 2):
            out.append(self.modes[j] | (self.modes[j + 1] << 4))
            for k in (j, j + 1):
                if self.modes[k]:
                    v = self.center[k]
                    if -127 <= v <= 127:
                        out.append(v & 255)
                    else:
                        out.extend(pack("<Bh", 128, v))
        return out


def _predictor(tags, points):
    center = np.rint(np.median(points, axis=0)).astype(np.int32)
    mad = np.abs(points - center).mean(axis=0)
    # Code zero-cost constants separately. Spread chooses a shared residual model.
    modes = np.clip(np.rint(np.log2(np.maximum(mad, 0.125))) + 4, 1, 14)
    modes = np.where(mad == 0, np.where(center == 0, 0, 15), modes)
    return Predictor(tags, center.tolist(), modes.astype(np.int32).tolist())


def _parts(labels):
    cuts = np.cumsum(np.bincount(labels))[:-1]
    return [v for v in np.split(labels.argsort(kind="stable"), cuts) if len(v)]


def _assign(rows, parts, weights):
    """Reassign nearby contours by estimated cost, without changing any points.

    A heavy-tailed model rewards constant features while allowing outliers. The
    prior favors frequent ranks and amortizes a fraction of each template's cost.
    The current label is always eligible, even outside the nearest ten centers.
    """
    count = np.array(list(map(len, parts)))
    centers = np.array([np.median(rows[ids], axis=0) for ids in parts])
    spread = np.array([np.abs(rows[ids] - c).mean(axis=0) for ids, c in zip(parts, centers)])
    scale = spread + 0.17
    base = np.log2(scale).sum(axis=1) - np.log2(count) + 1.5 * rows.shape[1] / count
    tree = cKDTree(centers * weights)
    labels = np.empty(len(rows), dtype=np.intp)
    for i, ids in enumerate(parts):
        labels[ids] = i

    def score(ids):
        deviation = (rows - centers[ids]) / scale[ids]
        return base[ids] + 1.32 * np.log2(1 + deviation * deviation).sum(axis=1)

    best = score(labels)
    for choice in tree.query(rows * weights, p=1, k=min(10, len(parts)))[1].T:
        cost = score(choice)
        improve = cost < best
        labels[improve] = choice[improve]
        best[improve] = cost[improve]
    return _parts(labels)


def _refine(rows, target):
    """Refine the tree leaves. A translation costs only two residuals."""
    parts = list(_clusters(rows, np.arange(len(rows)), target))
    weights = np.ones(rows.shape[1])
    weights[:2] = 0.04
    for distance in (2, 1, 1, 1):
        if len(parts) < 2:
            break
        centers = np.array([rows[ids].mean(axis=0) for ids in parts])
        tree = cKDTree(centers * weights)
        choices = tree.query(rows * weights, p=distance)[1]
        parts = _parts(choices)
    for _ in range(4):
        if len(parts) < 2:
            break
        parts = _assign(rows, parts, weights)
    return parts


def _train(groups, total, target):
    clusters = []
    for tags, samples in groups.items():
        rows = np.asarray([row for _, row in samples], dtype=np.int32)
        for indices in _refine(rows, target):
            predictor = _predictor(tags, rows[indices])
            clusters.append((predictor, [samples[i][0] for i in indices]))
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
                counts[mode + 1][min(z >> max(0, mode - 6), 63)] += 1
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
            shift = max(0, mode - 6)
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
            raise ValueError("MTF1 section exceeds 24-bit offset limit")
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
    metrics: Metrics, glyphs: dict[int, Glyph], *, grid=256, target=48, metadata=""
) -> bytes:
    """Return a reproducible pack. No global state, input order or timestamps."""
    metrics.check()
    if not glyphs or not 16 <= grid <= 16384 or target < 2:
        raise ValueError("expected glyphs, grid in 16..16384 and cluster target >= 2")
    codes = sorted(glyphs)
    ranges = b"".join(_ranges(codes))
    default = Counter(glyphs[cp].advance for cp in codes).most_common(1)[0][0]
    groups = defaultdict(list)
    info, rows = [], []
    for cp in codes:
        glyph = quantize(glyphs[cp], metrics.units, grid)
        try:
            glyph.check()
        except ValueError as exc:
            raise ValueError(f"U+{cp:04X}: {exc}") from exc
        info.append((glyph.advance, len(glyph.contours)))
        for contour in glyph.contours:
            tags, row = _features(contour)
            groups[tags].append((len(rows), row))
            rows.append(row)
    predictors, ranks = _train(groups, len(rows), target)
    del groups
    tables = _models(info, rows, predictors, ranks)
    table_bytes = b"".join(CDF.pack(*row) for row in tables)
    pi, shapes = _indexed(p.serialize() for p in predictors)

    def records():
        start = 0
        for advance, count in info:
            yield _pack_glyph(
                advance, default, start, start + count, rows, predictors, ranks, tables
            )
            start += count

    gi, data = _indexed(records())
    result = bytearray(HEADER.size)
    offsets = []
    for section in (ranges, table_bytes, pi, gi, shapes, data, metadata.encode("utf-8")):
        offsets.append(len(result))
        result.extend(section)
    HEADER.pack_into(
        result,
        0,
        b"MTF1",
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
