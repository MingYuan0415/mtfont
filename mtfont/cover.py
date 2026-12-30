"""Choose a minimum-cost sequence of templates within each glyph."""

import numpy as np


def minimum_cover(costs, lengths):
    """Return start indices and widths of runs covering each glyph exactly.

    Column k costs k + 1 contours. Equal totals prefer the shorter first
    run. An infinite edge can be skipped by a longer run from an earlier row.
    """
    costs = np.asarray(costs, dtype=np.float64)
    lengths = np.asarray(lengths)
    if lengths.ndim != 1 or costs.ndim != 2 or costs.shape[1] < 1:
        raise ValueError("invalid dimensions")
    if lengths.size and not np.issubdtype(lengths.dtype, np.integer):
        raise ValueError("lengths must be integers")
    lengths = lengths.astype(np.int64, copy=False)
    if np.any(lengths < 0) or lengths.sum() != costs.shape[0]:
        raise ValueError("inconsistent lengths or negative length")

    if not costs.shape[0]:
        return np.empty(0, dtype=np.intp), np.empty(0, dtype=np.intp)

    # Process all suffixes of the same length together. The recurrence stops
    # at glyph ends, so adjacent glyphs need no padding or sentinel rows.
    ends = np.cumsum(lengths)
    best = np.empty(len(costs))
    choice = np.zeros(len(costs), dtype=np.intp)
    for remaining in range(1, int(lengths.max()) + 1):
        start = ends[lengths >= remaining] - remaining
        width = min(remaining, costs.shape[1])
        candidates = costs[start, :width].copy()
        shorter = min(width, remaining - 1)
        candidates[:, :shorter] += best[start[:, None] + np.arange(1, shorter + 1)]
        selected = candidates.argmin(axis=1)
        best[start] = candidates[np.arange(len(start)), selected]
        choice[start] = selected + 1

    end = ends[lengths > 0]
    start = end - lengths[lengths > 0]
    if not np.isfinite(best[start]).all():
        raise ValueError("impossible coverage")
    used = np.zeros(len(costs), dtype=bool)
    while start.size:
        used[start] = True
        start = start + choice[start]
        more = start < end
        start, end = start[more], end[more]
    return np.flatnonzero(used), choice[used]
