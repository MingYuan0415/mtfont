"""Optional offline search over complete glyphs, using the existing MTF2 syntax."""

import ctypes as ct
from collections import defaultdict
from functools import lru_cache
from itertools import chain

import numpy as np

from .ans import SCALE, cdf
from .components import fit_groups, layout, predict_points
from .cover import minimum_cover
from .model import DIRECT_MODE, MODELS, Glyph, quantize
from .native import library
from .proof import limit_peaks

_I32 = np.ctypeslib.ndpointer(np.int32, flags="C_CONTIGUOUS")
_F64 = np.ctypeslib.ndpointer(np.float64, flags="C_CONTIGUOUS")
_U8 = np.ctypeslib.ndpointer(np.uint8, flags="C_CONTIGUOUS")


@lru_cache
def _host(name, *args):
    try:
        fn = getattr(library(), "mt_host_" + name)
    except AttributeError as exc:
        raise ValueError("rebuild mtfont_host to use encoder optimization") from exc
    fn.argtypes = args
    fn.restype = ct.c_int
    return fn


def _starts(lengths):
    return np.r_[np.int32(0), np.cumsum(lengths, dtype=np.int32)]


class Geometry:
    """Keep original and fitted points aligned while control points are removed."""

    def __init__(self, glyphs, codes, units, grid, fit_codes):
        self.units, self.grid = units, grid
        outlines = []
        self.lengths = []
        for cp in codes:
            glyph = quantize(glyphs[cp], units, grid)
            try:
                glyph.check()
            except ValueError as exc:
                raise ValueError(f"U+{cp:04X}: {exc}") from exc
            self.lengths.append(len(glyph.contours))
            # MTFont limits apply on the grid. A valid 16-bit source may
            # have coordinates outside that range before scaling.
            outlines.extend(glyphs[cp].contours if fit_codes else glyph.contours)
        self.glyphs = _starts(self.lengths)
        self.starts = _starts(list(map(len, outlines)))
        self.points = np.fromiter(
            chain.from_iterable(outlines), dtype=(np.int32, 3), count=int(self.starts[-1])
        )
        self.enabled = np.asarray([cp in fit_codes for cp in codes], dtype=np.uint8)
        if len(self.points) and self.enabled.any():
            self.source = self.points
            self.scale = grid / units
            self.base = self.source.copy()
            xy = self.base[:, :2]
            xy[:] = (xy * grid + units // 2) // units
            self.contours = self.starts
            # FreeType's bridge supplies signed 16-bit vertices. A Python
            # caller can also supply wider values, which cannot be probed.
            outside = (self.source[:, :2] < -32768) | (self.source[:, :2] > 32767)
            if outside.any():
                limits = self.contours[self.glyphs[1:]]
                self.enabled[np.searchsorted(limits, np.nonzero(outside)[0], side="right")] = 0
            fit = _host("fit", ct.c_size_t, _I32, _I32, _I32, ct.c_double, _U8, _I32)
            if fit(*self._inputs()):
                raise ValueError("invalid outline during curve fitting")
            keep = self.base[:, 2] >= 0
            self.starts = _starts(np.add.reduceat(keep, self.contours[:-1]))
            self.points = self.base[keep]

    def _inputs(self):
        return (
            len(self.lengths),
            self.glyphs,
            self.contours,
            self.source,
            self.scale,
            self.enabled,
            self.base,
        )

    def glyph(self, i, advance):
        first, last = self.glyphs[i : i + 2]
        contours = tuple(
            tuple(map(tuple, self.points[self.starts[j] : self.starts[j + 1]].tolist()))
            for j in range(first, last)
        )
        return Glyph(advance, contours)

    def sample(self, seq, ids):
        physical, _ = layout(seq)
        return self.points[self.starts[ids, None] + physical[1:] - 1, :2]

    def relax(self, groups, rates):
        """Map template references to physical vertices, including rectangle ties."""
        fields = np.empty((len(self.points), 2, 3), dtype=np.int32)
        for p, ids, _ in groups:
            physical, base = layout(p.tags)
            start = self.starts[ids]
            column = start[:, None] + physical[1:] - 1
            anchor = np.asarray(p.anchors).reshape(-1, 2)
            ref = np.where(anchor < 0, physical[base, None], anchor)
            fields[column, :, 0] = np.where(ref, start[:, None, None] + ref - 1, -1)
            fields[column, :, 1] = np.reshape(p.center, (-1, 2))
            fields[column, :, 2] = np.reshape(p.modes, (-1, 2))
            for tag in p.tags:
                if not tag:
                    fields[start + 1, :, 0] = np.column_stack((start + 2, start))
                    fields[start + 3, :, 0] = np.column_stack((start, start + 2))
                    fields[start + 1, :, 1:] = (0, -1)
                    fields[start + 3, :, 1:] = (0, -1)
                start = start + (len(tag) or 4)
        relax = _host(
            "relax", ct.c_size_t, _I32, _I32, _I32, ct.c_double, _U8, _I32, _I32, _F64, _I32
        )
        if relax(*self._inputs(), fields, rates, self.points):
            raise ValueError("invalid outline or prediction during grid refinement")


def _rates(groups):
    """Residual bits including escapes. Half a slot permits unseen symbols."""
    counts = np.zeros((MODELS, 64), dtype=np.int64)
    for p, _, samples in groups:
        modes = np.asarray(p.modes)
        varying = (modes > 0) & (modes < 15)
        modes = modes[varying]
        error = (samples - np.asarray(p.center))[..., varying]
        z = (error << 1) ^ (error >> 31)
        high = np.minimum(63, z >> np.maximum(0, modes - DIRECT_MODE))
        counts += np.bincount((modes * 64 + high).ravel(), minlength=counts.size).reshape(
            counts.shape
        )
    freq = np.zeros_like(counts, dtype=float)
    for i, row in enumerate(counts):
        if row.any():
            freq[i] = np.diff(cdf(row.tolist()))
    shift = np.maximum(0, np.arange(MODELS)[:, None] - DIRECT_MODE)
    high = np.minimum(63, np.arange(1024) >> shift)
    bits = np.take_along_axis(SCALE - np.log2(np.maximum(0.5, freq)), high, axis=1)
    rates = bits + np.where(high == 63, 17, shift)
    # During matching a constant may become variable when the cluster is refit.
    rates[[0, 15]] = 2 + np.clip(rates[2], 5, 7)
    rates[[0, 15], :5] = (0, 3, 3, 4, 4)
    return rates


def _spec(p):
    """Translate physical anchor numbers to columns of an absolute sample."""
    physical, base = layout(p.tags)
    anchors = np.asarray(p.anchors)
    refs = np.where(anchors < 0, base.repeat(2), np.searchsorted(physical, anchors))
    columns = np.where(refs, 2 * (refs - 1) + np.arange(len(refs)) % 2, -1)
    return np.column_stack((columns, p.center, p.modes))


def _match(samples, predictors, prior, rates):
    fields = np.asarray([_spec(p) for p in predictors], dtype=np.int32)
    n, width = samples.shape
    costs = np.empty((n, 2))
    indices = np.empty((n, 2), dtype=np.int32)
    match = _host(
        "match", ct.c_size_t, ct.c_size_t, ct.c_size_t, _I32, _I32, _F64, _F64, _F64, _I32
    )
    if match(n, width, len(predictors), samples, fields, prior, rates, costs, indices):
        raise ValueError("invalid matching predictor")
    return costs, indices[:, 0]


def _candidates(tags, groups, geometry):
    """Cache all occurrences of existing sequences inside glyph boundaries."""
    wanted = {p.tags: [] for p, _, _ in groups}
    widths = sorted({len(seq) for seq in wanted})
    for a, b in zip(geometry.glyphs, geometry.glyphs[1:]):
        for width in widths:
            for i in range(a, b - width + 1):
                ids = wanted.get(tuple(tags[i : i + width]))
                if ids is not None:
                    ids.append(i)
    for seq, ids in wanted.items():
        positions = np.asarray(ids, dtype=np.int32)
        samples = geometry.sample(seq, positions).reshape(len(ids), -1)
        wanted[seq] = positions, samples
    return wanted


def _savings(pool, second, positions, widths):
    """Cost of replacing each selected run by a peer or a shorter partition."""
    other = second[positions, widths - 1]
    for length in range(2, pool.shape[1] + 1):
        mask = widths == length
        start = positions[mask]
        best = np.zeros((len(start), length + 1))
        for offset in reversed(range(length)):
            width = min(length - offset, length - 1)
            edges = pool[start + offset, :width]
            best[:, offset] = (edges + best[:, offset + 1 : offset + width + 1]).min(axis=1)
        other[mask] = np.minimum(other[mask], best[:, 0])
    return other - pool[positions, widths - 1]


def _assign(groups, candidates, geometry, prune):
    rates = _rates(groups)
    uses = np.asarray([len(ix) for _, ix, _ in groups])
    overhead = np.asarray([8 * (3 + len(p.serialize())) for p, _, _ in groups])
    # An empirical rank prior also amortizes the index and template bytes.
    price = np.log2(uses.sum() / uses) + 0.70 * overhead / uses + 2.4
    by_shape = defaultdict(list)
    for i, (p, _, _) in enumerate(groups):
        by_shape[p.tags].append(i)
    pool = np.full((int(geometry.glyphs[-1]), max(map(len, by_shape))), np.inf)
    labels = np.full(pool.shape, -1, dtype=np.int32)
    second = pool.copy()

    def score(seq, ids):
        start, samples = candidates[seq]
        column = len(seq) - 1
        if not len(ids):
            pool[start, column] = np.inf
            return
        costs, selected = _match(samples, [groups[i][0] for i in ids], price[ids], rates)
        pool[start, column], second[start, column] = costs.T
        labels[start, column] = np.asarray(ids)[selected]

    for seq, ids in by_shape.items():
        score(seq, ids)
    positions, widths = minimum_cover(pool, geometry.lengths)
    selected = labels[positions, widths - 1]
    if prune:
        gain = _savings(pool, second, positions, widths)
        saved = np.bincount(selected, weights=gain, minlength=len(groups))
        drop = saved < 0.95 * overhead
        for seq, ids in by_shape.items():
            if not drop[ids].any():
                continue
            keep = np.asarray(ids)[~drop[ids]]
            if not len(keep) and len(seq) == 1:
                keep = [ids[saved[ids].argmax()]]
            score(seq, keep)
        # A combination of two individually cheap removals can break a path.
        # Keep its original edges available as expensive last resorts.
        missing = ~np.isfinite(pool[positions, widths - 1])
        pool[positions[missing], widths[missing] - 1] = 1e12
        positions, widths = minimum_cover(pool, geometry.lengths)
        selected = labels[positions, widths - 1]

    cuts = np.cumsum(np.bincount(selected, minlength=len(groups)))[:-1]
    partitions = np.split(positions[selected.argsort(kind="stable")], cuts)
    return _refit(groups, partitions, geometry)


def _refit(groups, partitions, geometry):
    result = []
    for (old, _, _), ids in zip(groups, partitions):
        if len(ids):
            p, samples = predict_points(old.tags, geometry.sample(old.tags, ids))
            result.append((p, ids, samples))
    return fit_groups(result)


def optimize_groups(groups, tags, geometry):
    candidates = _candidates(tags, groups, geometry)
    # The last assignment spends the savings from pruning on a fresh
    # match without discarding another template.
    for i in range(5):
        groups = _assign(groups, candidates, geometry, prune=i < 4)
    del candidates
    if geometry.enabled.any():
        # Moving vertices changes residual frequencies. Refresh predictors
        # between sweeps and once more after the local rendering check.
        for step in range(11):
            geometry.relax(groups, _rates(groups))
            if step == 10:
                limit_peaks(geometry)
            groups = _refit(groups, (ids for _, ids, _ in groups), geometry)
    return groups
