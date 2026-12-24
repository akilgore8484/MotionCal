"""0.42.0: a correction that meets the size limit while it is still being
improved. The strokes are real ones (SecKit, run 20261223-171033, 4th
harmonic at 10.3 mm/s, read from the Beacon), in mm/s^2."""
import cmath
import math
import unittest

from motioncal.phase import calibrate as cal

BASE = [complex(-1146.56, 626.93), complex(-1114.68, 793.82),
        complex(-1282.22, 558.9), complex(-1080.19, 450.53)]
TRIED = complex(376.52, 453.67)      # with the first estimate applied


def point(strokes, period=0.64, noise=6.):
    """A point fed with `strokes`(applied c) -> reading until it is done."""
    p = cal.Point(10.3, "pos", [4], period)
    n = 0
    while True:
        c = p.next_correction()
        if c is None or n > 12:
            return p, n
        p.add(c, {4: (strokes(n, c[4]), noise, 30.)})
        n += 1


class Limit(unittest.TestCase):
    def test_the_real_point_is_improved_and_not_left_at_the_limit(self):
        seen = []

        def strokes(n, c):
            if n < 4:
                return BASE[n]
            seen.append(c)
            if n == 4:
                return TRIED
            # the later ones: what all five real strokes together say
            cs = [0j] + [q[4] for q in cal.probe_set([4])] + [seen[0]]
            d, g, _ = cal.identify(cs, BASE + [TRIED])
            return d + g * c
        p, n = point(strokes)
        row = p.summary()["harmonics"]["4"]
        self.assertAlmostEqual(abs(seen[0]), 0.0798, 3)
        self.assertEqual(row["status"], "accepted")
        self.assertTrue(row["refitted"])
        self.assertNotIn("limited", row)
        self.assertLess(row["c_mag_rad"], 0.072)
        self.assertLess(row["after_um"], 1.0)        # 0.41.0: 3.6
        self.assertLessEqual(max(abs(c) for c in seen), cal.LIMIT_RAD[4])
        self.assertLessEqual(n, 4 + cal.REFINE_STEPS + 1)

    def test_a_need_beyond_the_limit_stays_within_it_and_is_marked(self):
        need = 0.09 * cmath.exp(1j * math.radians(-120.))
        g = complex(5000., 14000.)

        def strokes(n, c):
            # the probes make the need look smaller than it is
            return -g * need * (0.85 if 1 <= n <= 3 or n == 0 else 1.) + g * c
        p, _n = point(strokes)
        row = p.summary()["harmonics"]["4"]
        self.assertEqual(row["status"], "accepted")
        self.assertTrue(row["limited"])
        self.assertLessEqual(row["c_mag_rad"], cal.LIMIT_RAD[4])
        self.assertTrue(cal.new_point(row))

    def test_a_limited_point_between_two_good_ones_takes_their_value(self):
        def good(v, mag):
            c = mag * cmath.exp(1j * math.radians(-117.))
            return {"speed": v, "harmonics": {"4": {
                "status": "accepted", "old_gates": True, "freq": 4 * v / .64,
                "response": [16000., 70.], "after_um": 0.1, "before_um": 6.,
                "c": cal.to_table(c)}}}
        mid = good(10.3, 0.079)
        mid["harmonics"]["4"].update(limited=True, after_um=3.6)
        pts = {"pos": [good(8., 0.075), mid, good(13.4, 0.068)], "neg": []}
        got = cal.keep_neighbours(pts, [4])
        self.assertEqual([(x["speed"], x["h"]) for x in got], [(10.3, 4)])
        self.assertEqual(mid["harmonics"]["4"]["status"], cal.KEPT)
        # a stored result without the mark is as it was
        plain = good(10.3, 0.079)
        pts = {"pos": [good(8., 0.075), plain, good(13.4, 0.068)], "neg": []}
        self.assertEqual(cal.keep_neighbours(pts, [4]), [])

    def test_the_better_of_its_own_and_the_neighbours_value(self):
        """Neighbours that point elsewhere: their value would leave more than
        the point's own correction, which therefore stays, also when the
        table is built again."""
        def row(v, mag, deg, after, **kw):
            c = mag * cmath.exp(1j * math.radians(deg))
            return {"speed": v, "harmonics": {"4": dict({
                "status": "accepted", "old_gates": True, "freq": 4 * v / .64,
                "response": [16000., 70.], "after_um": after, "before_um": 7.,
                "c": cal.to_table(c)}, **kw)}}
        pts = {"pos": [row(7., .05, -60., .1),
                       row(10.3, .0765, -120., 1.2, limited=True),
                       row(16., .05, 180., .1)], "neg": []}
        for _ in range(2):
            self.assertEqual(cal.keep_neighbours(pts, [4]), [])
            self.assertEqual(len(cal.build_series(pts["pos"], 4)), 3)

    def test_a_second_fit_that_measures_worse_is_marked_too(self):
        base = [complex(-1146.56, 626.93), complex(-1114.68, 793.82),
                complex(-1282.22, 558.9), complex(-1080.19, 450.53)]

        def strokes(n, c):
            return base[n] if n < 4 else complex(376.52, 453.67) if n == 4 \
                else complex(500., 500.)
        p, _n = point(strokes)
        row = p.summary()["harmonics"]["4"]
        self.assertTrue(row["refitted"])
        self.assertTrue(row["limited"])

    def test_points_that_never_meet_the_limit_are_untouched(self):
        need = 0.05 * cmath.exp(1j * math.radians(-60.))
        g = complex(5000., 14000.)
        p, n = point(lambda n, c: -g * need + g * c)
        row = p.summary()["harmonics"]["4"]
        self.assertEqual(row["status"], "accepted")
        self.assertNotIn("refitted", row)
        self.assertNotIn("limited", row)
        self.assertEqual(n, 5)


if __name__ == "__main__":
    unittest.main()
