import ctypes
import math
import os
import unittest

LIB_PATH = os.environ.get("MTFONT_HOST_LIB")


def oracle(rows, width, count, samples, fields, prior, rates):
    out_c, out_i = [], []
    for r in range(rows):
        scored = []
        for p in range(count):
            cost = prior[p]
            for j in range(width):
                ref, guess, mode = fields[(p * width + j) * 3 : (p * width + j + 1) * 3]
                base = 0 if ref == -1 else samples[r * width + ref]
                d = samples[r * width + j] - base - guess
                cost += rates[mode * 1024 + min(1023, 2 * d if d >= 0 else -2 * d - 1)]
            scored.append((cost, p))
        scored.sort()
        pair = scored[:2]
        out_c += [pair[0][0], pair[1][0] if len(pair) > 1 else math.inf]
        out_i += [pair[0][1], pair[1][1] if len(pair) > 1 else -1]
    return out_c, out_i


@unittest.skipUnless(LIB_PATH, "MTFONT_HOST_LIB not set")
class MatchTest(unittest.TestCase):
    def setUp(self):
        self.lib = ctypes.CDLL(LIB_PATH)
        fn = self.lib.mt_host_match
        fn.restype = ctypes.c_int
        fn.argtypes = [
            ctypes.c_size_t,
            ctypes.c_size_t,
            ctypes.c_size_t,
            ctypes.POINTER(ctypes.c_int32),
            ctypes.POINTER(ctypes.c_int32),
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_double),
            ctypes.POINTER(ctypes.c_int32),
        ]
        self.fn = fn
        self.rates = [((m * 1024 + k) % 97) * 0.25 for m in range(16) for k in range(1024)]

    def run_case(self, rows, width, fields, prior):
        samples = [
            ((r * 7 + j * 13) % 32767) - 16383 for r in range(rows) for j in range(width)
        ]
        count = len(prior)
        s = (ctypes.c_int32 * len(samples))(*samples)
        f = (ctypes.c_int32 * len(fields))(*fields)
        pr = (ctypes.c_double * count)(*prior)
        rt = (ctypes.c_double * len(self.rates))(*self.rates)
        costs = (ctypes.c_double * (2 * rows))()
        idx = (ctypes.c_int32 * (2 * rows))()
        rc = self.fn(rows, width, count, s, f, pr, rt, costs, idx)
        exp_c, exp_i = oracle(rows, width, count, samples, fields, prior, self.rates)
        self.assertEqual(list(idx), exp_i)
        self.assertEqual(list(costs), exp_c)
        return rc

    def test_ties_runner_and_saturation(self):
        # Identical fields tie: smaller index first; count=1 leaves inf/-1 runner-up.
        self.assertEqual(
            self.run_case(3, 2, [-1, -32768, 0, 0, 32767, 15] * 3, [1.0, 1.0, 2.0]), 0
        )
        self.assertEqual(self.run_case(1, 1, [-1, 32767, 3], [0.5]), 0)
        # Saturated residuals exceed 1023; reference chains to earlier column.
        self.assertEqual(
            self.run_case(2, 3, [-1, -32768, 15, 0, 32767, 15, 1, 0, 15] * 2, [0.0, 0.0]),
            0,
        )

    def test_strict_improvements_and_early_exit(self):
        fields = [-1, -16383, 1, 0, 13, 7, 1, 14, 14]
        self.assertEqual(self.run_case(5, 3, fields * 6, [5, 3, 4, 0, 0, 123]), 0)

    def test_invalid_and_empty_rows(self):
        rt = (ctypes.c_double * len(self.rates))(*self.rates)
        for width, count, bad in [
            (0, 1, [-1, 0, 0]),
            (2049, 1, [-1, 0, 0]),
            (1, 0, []),
            (1, 1, [0, 0, 0]),
            (1, 1, [-1, 32768, 0]),
            (1, 1, [-1, 0, 16]),
        ]:
            f = (ctypes.c_int32 * len(bad))(*bad)
            c, i = (ctypes.c_double * 2)(), (ctypes.c_int32 * 2)()
            self.assertEqual(
                self.fn(
                    1,
                    width,
                    count,
                    (ctypes.c_int32 * max(1, width))(),
                    f,
                    (ctypes.c_double * max(1, count))(),
                    rt,
                    c,
                    i,
                ),
                1,
            )
        c, i = (ctypes.c_double * 2)(), (ctypes.c_int32 * 2)()
        self.assertEqual(
            self.fn(
                0,
                1,
                1,
                (ctypes.c_int32 * 1)(),
                (ctypes.c_int32 * 3)(-1, 0, 0),
                (ctypes.c_double * 1)(0),
                rt,
                c,
                i,
            ),
            0,
        )


if __name__ == "__main__":
    unittest.main()
