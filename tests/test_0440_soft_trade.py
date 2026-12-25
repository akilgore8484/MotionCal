"""0.44.0: the "needlessly soft" trade of 0.42.0 stays, inside the guard of
finding 39. A fit with half the smoothing may leave up to SOFT_PTS points
more over all resonances than the first pick, measured from the first pick;
more than that is refused."""
import types
import unittest

from motioncal import shaper_pick as sp
from motioncal.analysis import shaper_fit


def row(name, freq, left, peak, smoothing, ring):
    return types.SimpleNamespace(name=name, freq=freq, vibrs=left / 100.,
                                 _left=left, _peak=peak, _s=smoothing,
                                 _ring=ring)


def ctx(first, others):
    c = types.SimpleNamespace()
    c.policy = {"figure": "share"}
    c.left = c.judge = lambda r: r._left
    c.peak = lambda r: r._peak
    c.smoothing = lambda r: r._s
    c.barred = lambda r: False
    c.flat = []
    c.candidates = [(r.name, r) for r in [first] + others]
    c.fams = [(r.name, None, [r]) for r in [first] + others]
    c.ring = lambda r: r._ring
    c.leaves_more = lambda other, r: other._ring > r._ring + 1e-9
    return c


class SoftTrade(unittest.TestCase):
    def pick(self, other_ring):
        first = row("ei", 40., 1.0, 1.0, 0.24, 2.0)
        other = row("mzv", 46., 3.0, 3.0, 0.10, other_ring)
        d = shaper_fit.less_soft(ctx(first, [other]),
                                 {"chosen": first, "at": 0})
        return d["chosen"].name, d

    def test_half_the_smoothing_for_a_few_points_is_taken(self):
        name, d = self.pick(2.0 + sp.SOFT_PTS - 0.5)
        self.assertEqual(name, "mzv")
        self.assertIn("traded", d)

    def test_more_than_the_allowed_points_over_all_resonances_is_not(self):
        name, d = self.pick(2.0 + sp.SOFT_PTS + 0.5)
        self.assertEqual(name, "ei")
        self.assertNotIn("traded", d)

    def test_steps_cannot_add_up_past_the_limit(self):
        first = row("ei", 40., 1.0, 1.0, 0.40, 2.0)
        mid = row("mzv", 46., 3.0, 3.0, 0.20, 5.0)
        far = row("zvd", 60., 5.0, 5.0, 0.10, 9.0)   # 7 over the first pick
        d = shaper_fit.less_soft(ctx(first, [mid, far]),
                                 {"chosen": first, "at": 0})
        self.assertEqual(d["chosen"].name, "mzv")


if __name__ == "__main__":
    unittest.main()
