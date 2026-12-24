"""0.42.0: a pick must not be needlessly soft, small peaks count gradually,
a small peak only one of two sensors sees does not count for both, and rows
that leave a lot are labelled."""
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from motioncal import shaper_pick                        # noqa: E402
from motioncal.analysis import shaper_fit                # noqa: E402
from test_shaper_peak import R, choose, rec_row          # noqa: E402


class NotNeedlesslySoft(unittest.TestCase):
    def got(self, rs, **kw):
        o, rec = choose(rs, **kw)
        row = rec_row(o, rec)
        return (row["shaper"], row["freq"]), row, rec

    def mercury(self, **kw):
        """The Y axis of the owner's second printer, adxl345, 2026-12-23."""
        hump3 = dict(vib_pct=8.0, smoothing=0.064, max_accel=10400, peak=4.8)
        hump3.update(kw)
        return [R("mzv", 92.0, 23.7, 0.030, 24000, peak=10.7),
                R("ei", 101.4, 21.0, 0.034, 18900, peak=5.0),
                R("2hump_ei", 57.4, 4.1, 0.171, 3200, peak=4.0),
                R("3hump_ei", 54.0, 1.3, 0.290, 1600, peak=1.3),
                R("3hump_ei", 123.6, **hump3)]

    def test_the_mercurys_y_axis(self):
        got, row, rec = self.got(self.mercury(), accel=12000.)
        self.assertEqual(got, ("3hump_ei", 123.6))
        self.assertEqual(rec["traded"]["from"]["shaper"], "2hump_ei")
        self.assertEqual(rec["traded"]["from"]["freq"], 57.4)
        self.assertIn("2HUMP_EI 57.4 Hz leaves 4.1 % but rounds corners 2.7 "
                      "times as much (0.171 mm against 0.064)", row["why"])
        self.assertIn("2HUMP_EI 57.4 Hz", shaper_pick.rule_words(
            {"recommend": rec}))

    def test_the_limits(self):
        for kw in ({"vib_pct": 9.2},           # more than 5 points more
                   {"smoothing": 0.090},       # more than half the smoothing
                   {"peak": 6.5}):             # too much at the main peak
            got, _row, rec = self.got(self.mercury(**kw), accel=12000.)
            self.assertEqual(got, ("2hump_ei", 57.4), kw)
            self.assertNotIn("traded", rec)

    def test_a_pick_that_is_not_soft_is_left_alone(self):
        """0.10 mm or less: half of that is not worth five points."""
        rs = [R("mzv", 47.2, 0.1, 0.096, 6500, peak=2.0),
              R("mzv", 70.0, 4.9, 0.045, 13000, peak=5.9)]
        got, _row, rec = self.got(rs)
        self.assertEqual(got, ("mzv", 47.2))
        self.assertNotIn("traded", rec)

    def test_another_type_that_is_good_itself_and_clearly_less_soft(self):
        rs = [R("mzv", 40., 3.0, 0.160, 3000, peak=2.),
              R("ei", 75., 4.5, 0.110, 4500, peak=3.)]
        got, _row, rec = self.got(rs)
        self.assertEqual(got, ("ei", 75.))
        # nearly the same smoothing: the earlier type stays
        rs[1] = R("ei", 75., 4.5, 0.130, 4000, peak=3.)
        self.assertEqual(self.got(rs)[0], ("mzv", 40.))
        # and not when the pick rounds corners little anyway
        rs = [R("mzv", 60., 0.3, 0.040, 15000, peak=1.),
              R("ei", 90., 5.0, 0.029, 20000, peak=3.)]
        self.assertEqual(self.got(rs)[0], ("mzv", 60.))

    def test_nothing_good_enough_is_still_said(self):
        rs = [R("mzv", 40., 12., 0.200, 2500, peak=4.),
              R("2hump_ei", 45., 9., 0.300, 1500, peak=4.),
              R("3hump_ei", 90., 13., 0.090, 6000, peak=4.)]
        got, row, rec = self.got(rs)
        self.assertEqual(got, ("3hump_ei", 90.))
        self.assertTrue(rec["traded"]["none_good"])
        self.assertIn("look for a mechanical cause", row["why"])

    def test_never_zv(self):
        rs = self.mercury()[:4] + [R("zv", 90., 5., 0.03, 30000, peak=3.)]
        self.assertEqual(self.got(rs, accel=12000.)[0], ("2hump_ei", 57.4))

    def test_it_ends(self):
        """A chain of ever less smoothing ends at the last step."""
        rs = [R("mzv", 20., 1.0, 0.80, 700, peak=1.)] + [
            R("3hump_ei", 40. + 20. * i, 5. + 4. * i, 0.40 / 2 ** i, 3000,
              peak=1.) for i in range(4)]
        got, row, _rec = self.got(rs)
        self.assertLessEqual(row["vibrations_pct"], shaper_pick.SOFT_MAX)


class SmallPeaks(unittest.TestCase):
    def test_from_nothing_to_full(self):
        f = shaper_fit.small_peak_share
        self.assertEqual(f(0.05), 0.)
        self.assertEqual(f(0.03), 0.)
        self.assertAlmostEqual(f(0.065), 0.5)
        self.assertEqual(f(0.08), 1.)
        self.assertEqual(f(0.6), 1.)
        self.assertLess(f(0.053), 0.11)      # the bump that turned a result over

    def ring(self, chip, *spots):
        return {"chip": chip, "far": [], "spots": [
            {"freq": f, "rel": r, "main": m, "damping": 0.05, "weight": w}
            for f, r, m, w in spots]}

    def test_a_bump_of_one_sensor_does_not_count_for_both(self):
        a = self.ring("adxl345", (43., 1., True, 1.))
        b = self.ring("beacon", (25.6, 0.053, False, .3), (43., 1., True, .7))
        out = shaper_fit.seen_by_all([a, b], 3.)
        self.assertEqual([(p["chip"], p["freq"]) for p in out],
                         [("beacon", 25.6)])
        self.assertEqual([p["freq"] for p in b["spots"]], [43.])
        self.assertAlmostEqual(b["spots"][0]["weight"], 1.)

    def test_seen_by_both_or_not_small_it_counts(self):
        a = self.ring("adxl345", (24.9, 0.06, False, .3), (43., 1., True, .7))
        b = self.ring("beacon", (25.6, 0.053, False, .3), (43., 1., True, .5),
                      (90., 0.2, False, .2))
        self.assertEqual(shaper_fit.seen_by_all([a, b], 3.), [])
        self.assertEqual(len(b["spots"]), 3)

    def test_the_line_that_names_it(self):
        e = {"after_corner": {"sensors": []}, "recommend": {}, "seen_by_one": [
            {"chip": "beacon", "freq": 25.6, "rel": 0.053}]}
        self.assertEqual(shaper_pick.extra_lines(e), [
            "Not counted here: a small peak at 25.6 Hz (5 % of the main peak) "
            "that only the beacon shows."])


class RowsThatLeaveALot(unittest.TestCase):
    def rows(self, *left, key="vibrations_pct"):
        return [dict({"id": "o%d" % i, "tier": "main" if i == 0 else "all"},
                     **{key: v}) for i, v in enumerate(left)]

    def test_above_ten(self):
        o = self.rows(2., 9.9, 10.4, 30.)
        o[3]["caution"] = "Not recommended: ZV"
        shaper_pick.mark_lots_left(o, {"id": "o0"}, False)
        self.assertNotIn("caution", o[0])
        self.assertNotIn("caution", o[1])
        self.assertEqual(o[2]["caution"], "Not recommended: leaves more than "
                         "10 % of the vibration.")
        self.assertEqual(o[3]["caution"], "Not recommended: ZV")

    def test_not_when_the_recommended_row_leaves_as_much(self):
        o = self.rows(11.6, 11.7, 11.4, 25.)
        shaper_pick.mark_lots_left(o, {"id": "o1"}, False)
        self.assertEqual([bool(x.get("caution")) for x in o],
                         [False, False, False, True])

    def test_a_score_is_not_a_share(self):
        o = self.rows(3., 12., key="after_corner_pct")
        for x in o:
            x["vibrations_pct"] = 40.
        shaper_pick.mark_lots_left(o, {"id": "o0"}, True)
        self.assertEqual([bool(x.get("caution")) for x in o], [False, True])


if __name__ == "__main__":
    unittest.main()
