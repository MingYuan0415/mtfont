"""Cluster similar outlines and predict their coordinate deltas."""

from dataclasses import dataclass
from struct import pack

import numpy as np
from scipy.spatial import cKDTree

from .model import ANCHOR_FIRST, MEDIUM, MEDIUM_MAX, MEDIUM_MIN, SHORT_MIN, WIDE


def clusters(rows, indices, target):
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
    tags: tuple[bytes, ...]
    center: list[int]
    modes: list[int]
    anchors: list[int] | None = None

    def serialize(self):
        compact = self.anchors is not None
        out = bytearray()
        pos = 0
        for tags in self.tags:
            n = len(tags)
            if compact:
                out.append(min(n, 255))
            if not compact or n >= 255:
                out.extend(pack("<H", n))
            for start in range(0, n, 4):
                out.append(sum(t << (2 * i) for i, t in enumerate(tags[start : start + 4])))
            for _ in range(n or 2):
                out.append(self.modes[pos] | (self.modes[pos + 1] << 4))
                for k in (pos, pos + 1):
                    if not self.modes[k]:
                        continue
                    v = self.center[k]
                    if compact:
                        if self.anchors[k] >= 0:
                            out.append(ANCHOR_FIRST + self.anchors[k])
                        if SHORT_MIN <= v < MEDIUM_MIN:
                            out.append(v - SHORT_MIN)
                        elif MEDIUM_MIN <= v <= MEDIUM_MAX:
                            out.extend((MEDIUM, v - MEDIUM_MIN))
                        else:
                            out.extend(pack("<Bh", WIDE, v))
                    elif -127 <= v <= 127:
                        out.append(v & 255)
                    else:
                        out.extend(pack("<Bh", 128, v))
                pos += 2
        return out


def predictor(tags, points, *, compact=False):
    center = np.rint(np.median(points, axis=0)).astype(np.int32)
    mad = np.abs(points - center).mean(axis=0)
    # Code zero-cost constants separately. Spread chooses a shared residual model.
    spread = np.log2(np.maximum(mad, 0.125))
    if compact:
        # More modes for small residuals. A one-step change in the prediction
        # is especially valuable when most observations are one unit apart.
        modes = np.rint(np.where(spread < 1, 1.8 * spread + 6.4, spread + 8))
    else:
        modes = np.rint(spread) + 4
    modes = np.clip(modes, 1, 14)
    modes = np.where(mad == 0, np.where(center == 0, 0, 15), modes)
    return Predictor(tags, center.tolist(), modes.astype(np.int32).tolist())


def parts_by_label(labels):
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
    return parts_by_label(labels)


def refine(rows, target):
    """Refine the tree leaves. A translation costs only two residuals."""
    parts = list(clusters(rows, np.arange(len(rows)), target))
    weights = np.ones(rows.shape[1])
    weights[:2] = 0.04
    for distance in (2, 1, 1, 1):
        if len(parts) < 2:
            break
        centers = np.array([rows[ids].mean(axis=0) for ids in parts])
        tree = cKDTree(centers * weights)
        choices = tree.query(rows * weights, p=distance)[1]
        parts = parts_by_label(choices)
    for _ in range(4):
        if len(parts) < 2:
            break
        parts = _assign(rows, parts, weights)
    return parts
