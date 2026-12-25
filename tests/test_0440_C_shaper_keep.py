"""0.44.0, finding 52: a change of shaper is recommended only for at least
0.5 percentage point less ringing, or at least 10 % less smoothing with no
more ringing; otherwise the result says the setting in use is as good."""
import unittest

from motioncal.analysis import shaper_fit


def entry(cur, rec, figure="share", **kw):
    row = dict(rec, id="o0", role="recommended")
    e = {"recommend": {"id": "o0"}, "options": [row], "current": dict(cur),
         "figure": figure}
    e.update(kw)
    return e


def r(name, freq, vib, peak, sm, corner=None):
    d = {"shaper": name, "freq": freq, "vibrations_pct": vib,
         "at_peak_pct": peak, "smoothing": sm}
    if corner is not None:
        d["after_corner_pct"] = corner
    return d


class Keep(unittest.TestCase):
    def keep(self, e):
        shaper_fit.keep_current(e)
        return e["recommend"].get("keep")

    def test_the_reviews_example_is_as_good(self):
        # X from MZV 65.8 Hz to MZV 65.0 Hz, 2.9 % to 2.8 %
        k = self.keep(entry(r("mzv", 65.8, 2.9, 3.0, 0.0500),
                            r("mzv", 65.0, 2.8, 2.9, 0.0510)))
        self.assertIsNotNone(k)
        self.assertEqual((k["shaper"], k["freq"]), ("mzv", 65.8))
        self.assertIn("No need to change", k["text"])
        self.assertEqual(k["ringing_pct"], [2.9, 2.8])

    def test_half_a_point_less_ringing_is_a_change(self):
        self.assertIsNone(self.keep(entry(r("mzv", 60.0, 3.4, 3.0, 0.05),
                                          r("ei", 70.0, 2.9, 3.0, 0.06))))
        # on any figure the table shows
        self.assertIsNone(self.keep(entry(r("mzv", 60.0, 3.0, 3.6, 0.05),
                                          r("ei", 70.0, 3.0, 3.1, 0.06))))

    def test_ten_percent_less_smoothing_with_no_more_ringing_is_a_change(self):
        self.assertIsNone(self.keep(entry(r("ei", 60.0, 3.0, 3.0, 0.100),
                                          r("mzv", 62.0, 3.0, 2.9, 0.089))))

    def test_less_smoothing_but_more_ringing_is_not(self):
        k = self.keep(entry(r("ei", 60.0, 3.0, 3.0, 0.100),
                            r("mzv", 62.0, 3.2, 2.9, 0.080)))
        self.assertIsNotNone(k)

    def test_score_firmware_goes_by_after_a_corner(self):
        e = entry(r("smooth_mzv", 44.0, 1.0, 3.0, 0.12, corner=4.0),
                  r("smooth_mzv", 44.6, 0.9, 2.8, 0.118, corner=3.7),
                  figure="score", after_corner={"peaks": []})
        k = self.keep(e)
        self.assertEqual(k["figure"], "after_corner_pct")
        e = entry(r("smooth_mzv", 44.0, 1.0, 3.0, 0.12, corner=4.4),
                  r("smooth_mzv", 44.6, 0.9, 2.8, 0.118, corner=3.7),
                  figure="score", after_corner={"peaks": []})
        self.assertIsNone(self.keep(e))

    def test_never_for_zv_the_same_row_or_no_recommendation(self):
        self.assertIsNone(self.keep(entry(r("zv", 65.8, 2.9, 3.0, 0.05),
                                          r("mzv", 65.0, 2.8, 2.9, 0.051))))
        self.assertIsNone(self.keep(entry(r("mzv", 65.0, 2.8, 2.9, 0.051),
                                          r("mzv", 65.0, 2.8, 2.9, 0.051))))
        self.assertIsNone(self.keep(entry(r("mzv", 65.8, 2.9, 3.0, 0.05),
                                          r("mzv", 65.0, 2.8, 2.9, 0.051),
                                          untrusted="no signal")))


if __name__ == "__main__":
    unittest.main()


class Labels(unittest.TestCase):
    """H.md also-noticed: merged rows never carry an acceleration label they
    do not reach."""
    class R(object):
        def __init__(self, name, freq, vib, sm, acc):
            self.name, self.freq, self.vibrs = name, float(freq), vib / 100.
            self.smoothing, self.max_accel = float(sm), float(acc)
            self.score = self.smoothing * (self.vibrs + .01)

    def test_every_allows_label_is_met(self):
        import random
        import re
        rnd = random.Random(4)
        for _ in range(60):
            curves = {}
            for name in ("zv", "mzv", "ei", "2hump_ei", "3hump_ei"):
                f0 = rnd.uniform(40., 90.)
                curves[name] = [self.R(name, f0 + k * 0.2, rnd.uniform(0., 8.),
                                       rnd.uniform(.03, .2),
                                       rnd.choice([9700., 9960., 10050., 15000.]))
                                for k in range(6)]
            fw = curves["mzv"][0]
            o, _rec = shaper_fit.choose(curves, {"shaper": fw.name, "freq": fw.freq},
                                        10000., "Klipper")
            for row in o:
                for lab in [row["label"]] + row["also"]:
                    m = re.search(r"allows ([\d,]+) mm/s", lab)
                    if m:
                        need = float(m.group(1).replace(",", ""))
                        self.assertGreaterEqual(row["max_accel"], need - 50., lab)
