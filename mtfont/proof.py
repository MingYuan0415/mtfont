"""Check the largest local A8 errors introduced by grid refinement."""

import numpy as np

from .metrics import align_bitmaps
from .native import Outline, Raster

# More than a grid step can affect a stroke junction even when the mean
# outline distance is small. Probe several subpixel alignments near 1/3 px
# per grid step, with tighter A8 limits for the smaller probes.
_PROBES = ((96, 90), (64, 65), (56, 60))


def _outline(points, starts, first, end):
    vertices = points[starts[first] : starts[end]]
    out = Outline()
    out.count = len(vertices)
    out.contours = end - first
    for buffer, values in zip((out.x, out.y, out.tags), vertices.T):
        np.ctypeslib.as_array(buffer)[: out.count] = values
    np.ctypeslib.as_array(out.ends)[: out.contours] = (
        starts[first + 1 : end + 1] - starts[first] - 1
    )
    return out


def _peak(a, b):
    _, _, _, _, ref, got = align_bitmaps(a, b)
    diff = np.subtract(
        np.frombuffer(ref, np.uint8), np.frombuffer(got, np.uint8), dtype=np.int16
    )
    return int(np.abs(diff).max(initial=0))


def _check_glyph(raster, geometry, first, end, baseline):
    units, grid = geometry.units, geometry.grid
    starts, points = geometry.starts, geometry.points
    span = slice(starts[first], starts[end])
    if np.array_equal(points[span], baseline[span]):
        return
    src = _outline(geometry.source, geometry.contours, first, end)
    # Bound the reference and candidate buffers for oversized outlines.
    extent = int(np.ptp(points[span, :2], axis=0).max()) + 2
    cap = 512 * grid // extent
    if not cap:
        points[span] = baseline[span]
        return
    probes = []
    for size, threshold in _PROBES:
        px = min(cap, size, max(1, size * grid // 320))
        probes.append((px, threshold, raster.render(src, px, units, units, reference=True)))

    def error():
        out = _outline(points, starts, first, end)
        return max(
            _peak(ref, raster.render(out, px, units, grid)) - threshold
            for px, threshold, ref in probes
        )

    best = error()
    if best <= 0:
        return
    # Revert just the contour responsible for a peak. Overlapping contours
    # can hide one another, so also try the entire pre-refinement glyph.
    for j in range(first, end):
        part = slice(starts[j], starts[j + 1])
        if np.array_equal(points[part], baseline[part]):
            continue
        saved = points[part].copy()
        points[part] = baseline[part]
        cost = error()
        if cost <= 0:
            return
        if cost < best:
            best = cost
        else:
            points[part] = saved
    saved = points[span].copy()
    points[span] = baseline[span]
    if error() >= best:
        points[span] = saved


def limit_peaks(geometry):
    baseline = geometry.base[geometry.base[:, 2] >= 0]
    with Raster() as raster:
        for i in np.flatnonzero(geometry.enabled):
            first, end = geometry.glyphs[i : i + 2]
            _check_glyph(raster, geometry, first, end, baseline)
