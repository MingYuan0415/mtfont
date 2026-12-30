import unittest

import numpy as np

from mtfont.cover import minimum_cover


def brute(costs, lengths):
    # Independent brute force: enumerate all partitions per glyph, pick min cost
    # then lexicographically smallest concatenated widths. Exact integer costs.
    bounds = np.cumsum([0] + list(lengths))
    w_max = costs.shape[1]

    def parts(pos, end):
        if pos == end:
            yield []
            return
        for k in range(1, min(end - pos, w_max) + 1):
            for rest in parts(pos + k, end):
                yield [k] + rest

    best_ws, best_starts = [], []
    for g in range(len(lengths)):
        s, e = int(bounds[g]), int(bounds[g + 1])
        opts = []
        for p in parts(s, e):
            pos, c = s, 0.0
            for k in p:
                c += costs[pos, k - 1]
                pos += k
            if np.isfinite(c):
                opts.append((c, p))
        if not opts:
            raise ValueError("impossible")
        _, p = min(opts, key=lambda t: (t[0], t[1]))
        pos = s
        for k in p:
            best_starts.append(pos)
            best_ws.append(k)
            pos += k
    return np.array(best_starts, dtype=np.int64), np.array(best_ws, dtype=np.int64)


class TestMinimumCover(unittest.TestCase):
    def test_small_deterministic(self):
        rng = np.random.default_rng(7)
        for _ in range(30):
            lengths = [int(x) for x in rng.integers(0, 5, size=4)]
            n = sum(lengths)
            # small integer-valued floats keep tie comparisons exact
            costs = rng.integers(0, 4, size=(n, 3)).astype(float)
            costs[rng.random(costs.shape) < 0.25] = np.inf
            costs_copy = costs.copy()
            try:
                es, ew = brute(costs, lengths)
            except ValueError:
                with self.assertRaises(ValueError):
                    minimum_cover(costs, lengths)
                continue
            s, w = minimum_cover(costs, lengths)
            np.testing.assert_array_equal(s, es)
            np.testing.assert_array_equal(w, ew)
            self.assertTrue(np.issubdtype(s.dtype, np.integer))
            np.testing.assert_array_equal(costs, costs_copy)  # not mutated

    def test_empty_ties_zero_lengths(self):
        s, w = minimum_cover(np.empty((0, 3)), [])
        self.assertEqual(s.shape, (0,))
        self.assertEqual(w.shape, (0,))
        # all zero costs -> tie broken by lexicographically smallest widths [1,1,1]
        s, w = minimum_cover(np.zeros((3, 3)), [0, 3, 0])
        np.testing.assert_array_equal(s, [0, 1, 2])
        np.testing.assert_array_equal(w, [1, 1, 1])
        # [1, 2] and [2, 1] tie. The smaller first width wins.
        s, w = minimum_cover(np.ones((3, 2)), [3])
        np.testing.assert_array_equal(w, [1, 2])

    def test_boundaries_and_unreachable_skipped(self):
        # Cheap crossing k=2 at contour 0 must not be used to cross glyph boundary at 1.
        costs = np.array([[5.0, 0.0], [1.0, 3.0], [1.0, np.inf]])
        s, w = minimum_cover(costs, [1, 2])
        np.testing.assert_array_equal(s, [0, 1, 2])
        np.testing.assert_array_equal(w, [1, 1, 1])
        # Contour 1 unreachable directly (all inf), skipped by k=2 span from contour 0.
        c2 = np.array([[0.0, 2.0], [np.inf, np.inf], [0.0, np.inf]])
        s, w = minimum_cover(c2, [2, 1])
        np.testing.assert_array_equal(s, [0, 2])
        np.testing.assert_array_equal(w, [2, 1])

    def test_impossible_and_255_limit(self):
        with self.assertRaises(ValueError):
            minimum_cover(np.array([[0.0, np.inf], [np.inf, np.inf]]), [2])
        # Impossible because W=1 cannot jump over disabled contour 1
        with self.assertRaises(ValueError):
            minimum_cover(np.array([[0.0], [np.inf], [0.0]]), [3])
        costs = np.ones((255, 8))
        s, w = minimum_cover(costs, [255])
        self.assertEqual(int(w.sum()), 255)
        self.assertEqual(int(s[0]), 0)
        self.assertEqual(len(s), 32)
        self.assertEqual(w[0], 7)
        for bad in ([-1, 256], [100, 200]):
            with self.assertRaises(ValueError):
                minimum_cover(np.ones((255, 8)), bad)
        with self.assertRaises(ValueError):
            minimum_cover(np.ones((4, 2)), [3])


if __name__ == "__main__":
    unittest.main()
