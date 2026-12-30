"""Group repeated sequences of contours and choose earlier points as predictors.

All substitutions are lossless on the quantized grid. The search is offline.
A component expands to consecutive contours within a single glyph, in order.
"""

from collections import defaultdict
from itertools import chain

import numpy as np
from scipy.spatial import cKDTree

from .ans import SCALE, cdf
from .model import (
    ANCHOR_FIRST,
    COMPACT_DIRECT,
    MEDIUM,
    MEDIUM_MAX,
    MEDIUM_MIN,
    MODELS,
    SHORT_MIN,
)
from .predictors import clusters, parts_by_label, predictor, refine

# Bound the search even for outlines with hundreds of contours or points.
_MAX_RUN = 8
_MAX_FEATURES = 128
_MAX_ANCHOR = MEDIUM - ANCHOR_FIRST - 1


def _rate(samples, total):
    """Estimate the rank and residual bits for each use of a shared template."""
    error = np.abs(samples - np.median(samples, axis=0))
    spread = error.mean(axis=0)
    fixed = np.log2(total / len(samples)) + np.log2(1 + 2 * spread).sum()
    return fixed + 1.32 * np.log2(1 + (error / (spread + 0.17)) ** 2).sum(axis=1)


def _matrix(tags, positions, starts, values):
    """Make every later contour origin relative to the first for clustering."""
    width = starts[positions[0] + len(tags)] - starts[positions[0]]
    rows = values[starts[positions, None] + np.arange(width)]
    offset = 0
    for tag in tags[:-1]:
        offset += 2 * (len(tag) or 2)
        rows[:, offset : offset + 2] -= rows[:, :2]
    return rows


def _runs(tags, lengths, starts, values, target):
    """Select profitable, non-overlapping runs. Charge a template only once."""
    total = len(tags)
    chosen = np.ones(total, dtype=np.uint8)
    minimum = max(4, target // 2)
    if total < minimum * 2:
        return chosen
    singles = defaultdict(list)
    for i, tag in enumerate(tags):
        singles[tag].append(i)
    bits = np.empty(total)
    for tag, ids in singles.items():
        ids = np.asarray(ids)
        data = _matrix((tag,), ids, starts, values)
        for part in refine(data, target):
            bits[ids[part]] = _rate(data[part], total)
    costs = np.r_[0, bits.cumsum()]
    ends = np.cumsum(lengths)
    candidates = []
    for size in range(2, _MAX_RUN + 1):
        groups = defaultdict(list)
        first = 0
        for end in ends:
            for i in range(first, end - size + 1):
                if starts[i + size] - starts[i] <= _MAX_FEATURES:
                    groups[tuple(tags[i : i + size])].append(i)
            first = end
        for seq, ids in groups.items():
            if len(ids) < minimum:
                continue
            ids = np.asarray(ids)
            data = _matrix(seq, ids, starts, values)
            # Use a cheap initial assignment. Only selected runs will undergo
            # full refinement, alongside the remaining individual contours.
            parts = list(clusters(data, np.arange(len(ids)), minimum))
            if len(parts) > 1:
                weighted = data.astype(float)
                weighted[:, :2] *= 0.22
                tree = cKDTree([weighted[p].mean(axis=0) for p in parts])
                parts = parts_by_label(tree.query(weighted, p=1)[1])
            for part in parts:
                if len(part) < 4:
                    continue
                at = ids[part]
                gain = costs[at + size] - costs[at] - _rate(data[part], total)
                # Include the index, lengths, packed tags, modes and predictions.
                overhead = 8 * (3 + size + 1.5 * data.shape[1])
                score = (gain.clip(min=0).sum() - overhead) / len(at)
                if score > 0:
                    candidates.append((score / np.sqrt(size), size, at, gain, overhead))

    taken = np.zeros(total, dtype=bool)
    for _, size, at, gain, overhead in sorted(candidates, key=lambda item: -item[0]):
        available = gain > 0
        for j in range(size):
            available &= ~taken[at + j]
        # Repetitions of the same tag sequence can overlap within a glyph.
        last = -1
        for j in np.flatnonzero(available):
            if at[j] < last:
                available[j] = False
            else:
                last = at[j] + size
        if gain[available].sum() <= overhead:
            continue
        keep = at[available]
        chosen[keep] = size
        for j in range(size):
            taken[keep + j] = True
    return chosen


def _predict(seq, rows):
    """Choose an independent, already emitted reference for each axis."""
    n, width = rows.shape
    points = rows.reshape(n, -1, 2).copy()
    # Index zero denotes the origin. Rectangles emit four physical points but
    # only the first and the diagonally opposite point are explicit here.
    physical = [0]
    base = np.arange(width // 2)
    first = count = 0
    for tag in seq:
        stop = first + (len(tag) or 2)
        base[first] = 0
        if first:
            points[:, first] += points[:, 0]
        points[:, first:stop] = np.cumsum(points[:, first:stop], axis=1)
        physical.extend(count + j + 1 for j in (range(len(tag)) if tag else (0, 2)))
        count += len(tag) or 4
        first = stop

    coords = np.zeros((n, width // 2 + 1, 2), dtype=np.int32)
    coords[:, 1:] = points
    refs = np.repeat(base[:, None], 2, axis=1)
    if n >= 3 and width <= _MAX_FEATURES:
        # Var(a-b) from a small covariance matrix avoids building a tensor
        # proportional to the product of sample count and point count squared.
        mean = coords.mean(axis=0)
        centered = coords - mean
        cov = centered.transpose(2, 1, 0) @ centered.transpose(2, 0, 1) / n
        var = np.diagonal(cov, axis1=1, axis2=2)
        diff = var[:, 1:, None] + var[:, None, :-1] - 2 * cov[:, 1:, :-1]
        cost = n * np.log2(1 + 3 * np.sqrt(diff.clip(min=0))).transpose(1, 2, 0)
        source = np.arange(width // 2)
        custom = source[None, :] != base[:, None]
        # Include the anchor prefix and estimated bytes beyond a short guess.
        offset = mean[1:, None, :] - mean[None, :-1, :]
        cost += 8 * custom[:, :, None]
        cost += 8 * ((offset < SHORT_MIN) | (offset > MEDIUM_MIN - 1))
        cost += 8 * ((offset < SHORT_MIN) | (offset > MEDIUM_MAX))
        invalid = (source[None, :] > source[:, None]) | (
            custom & (np.asarray(physical[:-1]) > _MAX_ANCHOR)
        )
        cost[invalid] = np.inf
        refs = cost.argmin(axis=1)
    deltas = (points - coords[:, refs, [0, 1]]).reshape(n, width)
    pred = predictor(seq, deltas, compact=True)
    # -1 means the usual origin or preceding point. Explicit zero offsets still
    # need a prediction byte when their base is overridden.
    anchors = np.where(refs == base[:, None], -1, np.asarray(physical)[refs])
    pred.anchors = anchors.ravel().tolist()
    for j, ref in enumerate(pred.anchors):
        if ref >= 0 and pred.modes[j] == 0:
            pred.modes[j] = 15
    return pred, deltas


def _fit(columns):
    """Minimize residual bits at fixed anchors by re-estimating shared CDFs.

    Collapse equal observations of each varying coordinate. Deltas of two
    valid grid points always fit in signed 16 bits, so the pair (field, value)
    fits in one sortable key. Constants never enter the entropy stream.
    """
    keys = []
    fields = []
    for pred, samples in columns:
        modes = np.asarray(pred.modes)
        varying = np.flatnonzero((modes > 0) & (modes < 15))
        if len(varying):
            axes = np.arange(len(varying), dtype=np.int64) + len(fields)
            keys.append(((axes << 16) + (samples[:, varying] + 32768)).ravel())
            fields.extend((pred, j) for j in varying.tolist())
    if not fields:
        return
    keys, weight = np.unique(np.concatenate(keys), return_counts=True)
    field = (keys >> 16).astype(np.int32)
    values = (keys & 65535).astype(np.int32) - 32768
    center = np.array([p.center[j] for p, j in fields], dtype=np.int32)
    modes = np.array([p.modes[j] for p, j in fields], dtype=np.int32)

    def symbols(mode, error):
        z = (error << 1) ^ (error >> 31)
        shift = np.maximum(0, mode - COMPACT_DIRECT)
        high = np.minimum(63, z >> shift)
        return 64 * mode + high, np.where(high == 63, 17, shift)

    for _ in range(8):
        current = modes[field]
        delta = values - center[field]
        symbol, extra = symbols(current, delta)
        counts = np.bincount(symbol, weights=weight, minlength=MODELS * 64)
        frequencies = np.zeros((MODELS, 64))
        for i, row in enumerate(counts.astype(np.int64).reshape(MODELS, 64)):
            if row.any():
                frequencies[i] = np.diff(cdf(row.tolist()))
        # Half a slot lets the search introduce a previously unseen symbol.
        bits = SCALE - np.log2(np.maximum(0.5, frequencies.ravel()))
        best = np.bincount(field, weights=weight * (bits[symbol] + extra))
        new_modes, new_center = modes.copy(), center.copy()
        for move in (-1, 0, 1):
            for change in (-1, 0, 1):
                if move == change == 0:
                    continue
                candidate = np.clip(modes + change, 1, 14)
                symbol, extra = symbols(candidate[field], delta - move)
                cost = np.bincount(field, weights=weight * (bits[symbol] + extra))
                take = (cost < best) & (center + move >= -32768) & (center + move <= 32767)
                new_modes[take] = candidate[take]
                new_center[take] = center[take] + move
                best[take] = cost[take]
        if np.array_equal(modes, new_modes) and np.array_equal(center, new_center):
            break
        modes, center = new_modes, new_center

    for (pred, j), mode, guess in zip(fields, modes.tolist(), center.tolist()):
        pred.modes[j], pred.center[j] = mode, guess


def train_components(info, tags, rows, target):
    """Return components in stream order and predictors in frequency order."""
    starts = np.r_[0, np.cumsum(list(map(len, rows)), dtype=np.int64)]
    values = np.fromiter(chain.from_iterable(rows), dtype=np.int32, count=starts[-1])
    runs = _runs(tags, [count for _, count in info], starts, values, target)
    parts = defaultdict(list)
    counts = []
    cursor = 0
    for advance, count in info:
        stop = cursor + count
        n = 0
        while cursor < stop:
            width = int(runs[cursor])
            parts[tuple(tags[cursor : cursor + width])].append(cursor)
            cursor += width
            n += 1
        counts.append((advance, n))

    grouped = []
    transformed = [None] * len(tags)
    for seq, ids in parts.items():
        ids = np.asarray(ids)
        data = _matrix(seq, ids, starts, values)
        # Four-value rectangles can share a larger cluster. A long component
        # benefits from finer shape matching before fitting its residuals.
        limit = target if len(seq) == 1 else max(2, target * 3 // 5)
        if seq == (b"",):
            limit *= 2
        for part in refine(data, limit):
            predictor, samples = _predict(seq, data[part])
            indexes = ids[part].tolist()
            grouped.append((predictor, indexes, samples))
            for i, row in zip(indexes, samples.tolist()):
                transformed[i] = row
    _fit((p, samples) for p, _, samples in grouped)
    grouped.sort(key=lambda item: -len(item[1]))
    ranks = [None] * len(tags)
    for rank, (_, ids, _) in enumerate(grouped):
        for i in ids:
            ranks[i] = rank
    return (
        counts,
        [v for v in transformed if v is not None],
        [p for p, _, _ in grouped],
        [r for r in ranks if r is not None],
    )
