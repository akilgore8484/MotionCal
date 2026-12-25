"""0.41.0, second round: the input shaper recommendation on a firmware whose
own figure is a score and not a share of the vibration (Kalico bleeding edge).

Why: an investigation of that firmware's own scoring and
development notes 0.41.0, KALICO2. The owner's decision: "keep kalico working the
same as stock klipper - least smoothing."

* which firmware gets the rule is read off the installed code (each firmware
  in a process of its own: KlipperFit keeps the first module it loads);
* the rule on stand-in results with made-up numbers;
* the rule on the numbers of the owner's four real Kalico recordings and of
  two test signals with known resonances
  (tests/data/shaper_kalico_0410.json: derived figures, no recordings);
* stock Klipper and Kalico main are not touched: the rows of the stock
  recordings (tests/data/shaper_real_0410.json) and a full fit come out as
  before;
* the words: the firmware's figure is never called vibration left.
"""
import json
import os
import re
import subprocess
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
KLIPPER = os.environ.get("KLIPPER", "/home/claude/ref/klipper")
KALICO = os.environ.get("KALICO_BE", "/tmp/kalico_src/be")
KALICO_MAIN = os.environ.get("KALICO_MAIN", "/tmp/kalico_src/main")


def have(tree):
    return os.path.exists(os.path.join(tree, "klippy", "extras",
                                       "shaper_calibrate.py"))


from motioncal import report_sections, runs, shaper_pick   # noqa: E402
from motioncal.analysis import shaper_fit                   # noqa: E402
import test_shaper_peak as tp                               # noqa: E402

R = tp.R
SCORE = shaper_fit.score_policy


def choose(results, fw=None, accel=None, picks=None, policy=None, peak_hz=44.7):
    curves, t = {}, {}
    for r in results:
        curves.setdefault(r.name, []).append(r)
        t.setdefault(r.name, r)
    for r in picks or []:
        t[r.name] = r
    fw = fw or results[0]
    return shaper_fit.choose(
        curves, {"shaper": fw.name, "freq": fw.freq}, accel, "Kalico",
        type_picks=t, at_peak=lambda r: r.peak, peak_hz=peak_hz,
        policy=policy or SCORE())


def main(o, role):
    return next((x for x in o if x["role"] == role), None)


def in_process(tree, code):
    """Run `code` with one firmware tree loaded; it prints one JSON value."""
    src = ("import sys, json\nsys.dont_write_bytecode = True\n"
           "sys.path.insert(0, %r)\nsys.path.insert(0, %r)\n"
           "TREE = %r\n" % (ROOT, os.path.join(ROOT, "tests"), tree)) + code
    out = subprocess.run([sys.executable, "-c", src], capture_output=True,
                         text=True, timeout=600)
    if out.returncode:
        raise AssertionError(out.stderr[-3000:])
    return json.loads(out.stdout.strip().splitlines()[-1])


DETECT = '''
from motioncal.analysis import shaper_fit
k = shaper_fit.KlipperFit(TREE)
p = shaper_fit.policy_for(k)
print(json.dumps({"velocity": k.velocity_estimate(), "figure": k.figure(),
                  "flavour": k.flavour(), "policy_figure": p["figure"],
                  "rule": p["rule"],
                  "own": [p[n] is not None for n in ("recommended", "robust", "max_accel")]}))
'''


class WhichFirmware(unittest.TestCase):
    """The rule keys on the estimate the installed code uses, not on a name."""

    @unittest.skipUnless(have(KALICO), "Kalico bleeding edge not available")
    def test_kalico_bleeding_edge_gets_it(self):
        d = in_process(KALICO, DETECT)
        self.assertEqual(d, {"velocity": True, "figure": "score",
                             "flavour": "kalico-smooth", "policy_figure": "score",
                             "rule": "least_smoothing", "own": [True, True, True]})

    @unittest.skipUnless(have(KLIPPER), "Klipper not available")
    def test_stock_klipper_does_not(self):
        d = in_process(KLIPPER, DETECT)
        self.assertEqual(d, {"velocity": False, "figure": "share",
                             "flavour": "klipper", "policy_figure": "share",
                             "rule": None, "own": [False, False, False]})

    @unittest.skipUnless(have(KALICO_MAIN), "Kalico main not available")
    def test_kalico_main_does_not(self):
        d = in_process(KALICO_MAIN, DETECT)
        self.assertEqual(d, {"velocity": False, "figure": "share",
                             "flavour": "kalico", "policy_figure": "share",
                             "rule": None, "own": [False, False, False]})

    def test_either_sign_counts(self):
        class Mod:
            pass

        class Fit:
            _fit_params = ["shaper_cfg", "calibration_data"]
            cal_mod = Mod()
            velocity_estimate = shaper_fit.KlipperFit.velocity_estimate
            figure = shaper_fit.KlipperFit.figure
            figure_basis = shaper_fit.KlipperFit.figure_basis

            def estimate_behaviour(self):
                return "share"
        k = Fit()
        self.assertFalse(k.velocity_estimate())
        self.assertEqual(shaper_fit.policy_for(k), shaper_pick.default_policy())
        k._fit_params = ["shaper_cfg", "estimate_shaper"]
        self.assertTrue(k.velocity_estimate())
        self.assertEqual(shaper_fit.policy_for(k)["rule"], "least_smoothing")
        k._fit_params = ["shaper_name"]
        Mod.step_response_min_velocity = staticmethod(lambda z: 0.)
        self.assertEqual(k.figure(), "score")
        del Mod.step_response_min_velocity

    def test_a_firmware_that_cannot_be_told_is_treated_as_a_score(self):
        """The safe side (third round): its figure then decides nothing."""
        p = shaper_fit.policy_for(object())
        self.assertEqual((p["figure"], p["rule"], p.get("figure_unknown")),
                         ("score", "least_smoothing", True))

    def test_the_figures(self):
        self.assertEqual(shaper_pick.ACCEL_PEAK_MAX, 10.0)
        self.assertEqual(shaper_pick.GOOD_PCT, 5.0)
        p = SCORE()
        self.assertEqual((p["tie_pct"], p["peak_tie_by"], p["accel_peak_max"]),
                         (0.5, 1.0, 10.0))
        d = shaper_pick.default_policy()
        self.assertEqual((d["figure"], d["rule"]), ("share", None))


class LeastSmoothing(unittest.TestCase):
    """Recommended: of the listed types' fits that leave 5 % or less at the
    main peak, the one with the least smoothing."""

    def rows(self):
        # shaped like the real Y axis (adxl345): Kalico's classic fits sit
        # far above the 43.6 Hz peak and score well all the same
        return [R("smooth_zv", 39.2, 3.16, 0.1089, 5500, peak=14.0),
                R("smooth_mzv", 42.0, 0.74, 0.1194, 5000, peak=4.2),
                R("smooth_ei", 32.4, 0.12, 0.2268, 2600, peak=3.5),
                R("smooth_2hump_ei", 40.5, 0.42, 0.1517, 4000, peak=3.5),
                R("smooth_zvd_ei", 45.0, 0.27, 0.1810, 3300, peak=0.3),
                R("smooth_si", 40.5, 0.41, 0.1529, 3900, peak=3.4),
                R("zv", 104.0, 13.78, 0.0186, 41800, peak=75.7),
                R("mzv", 51.6, 3.45, 0.0770, 7800, peak=15.4),
                R("ei", 70.8, 5.00, 0.0658, 9100, peak=24.7),
                R("2hump_ei", 65.8, 0.87, 0.1302, 4600, peak=0.7),
                R("3hump_ei", 72.6, 0.37, 0.1685, 3600, peak=3.9)]

    def test_the_good_fit_with_the_least_smoothing(self):
        rs = self.rows()
        o, rec = choose(rs, fw=rs[4])
        row = tp.rec_row(o, rec)
        self.assertEqual((row["shaper"], row["freq"]), ("smooth_mzv", 42.0))
        self.assertEqual(row["why"], "SMOOTH_MZV leaves 4.2 % at the main peak and "
                                     "smooths least of the fits at 5 % or less.")
        tp.one_sentence(self, row["why"])
        self.assertEqual(rec["rule"], "least_smoothing")
        self.assertFalse(rec["peak"]["lot"])
        self.assertEqual(rec["peak"]["text"], "")
        # what was passed over on the way, by the main peak and not by the score
        self.assertEqual([s["from"] for s in rec["steps"]], ["ei", "mzv"])
        self.assertIn("leaves 15.4 % at the main peak, above 5 %", rec["steps"][1]["why"])

    def test_the_score_plays_no_part(self):
        """0.40.3 and the first round took MZV 51.6: its score is 3.45,
        "under 5 %", while it leaves 15.4 % of the main peak."""
        rs = self.rows()
        o, rec = choose(rs, fw=rs[4], policy=shaper_pick.default_policy())
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "mzv")
        for r in rs:                       # any score at all: the same answer
            r.vibrs = 0.9
        o, rec = choose(rs, fw=rs[4])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "smooth_mzv")

    def test_equal_smoothing_goes_to_the_earlier_type_then_the_classic(self):
        a = [R("smooth_mzv", 69.4, 0.5, 0.0437, 13700, peak=2.9),
             R("mzv", 68.4, 1.0, 0.0437, 13700, peak=4.0),
             R("ei", 81.0, 0.1, 0.0437, 11900, peak=2.8),
             R("smooth_ei", 30.0, 0.1, 0.2, 2000, peak=1.0)]
        o, rec = choose(a, fw=a[3])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "mzv")
        b = [R("smooth_mzv", 69.4, 0.5, 0.0437, 13700, peak=2.9),
             R("ei", 81.0, 0.1, 0.0437, 11900, peak=2.8),
             R("smooth_ei", 30.0, 0.1, 0.2, 2000, peak=1.0)]
        o, rec = choose(b, fw=b[2])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "smooth_mzv")

    def test_smoothing_is_compared_as_stored_one_decimal_finer_than_shown(self):
        """The real X axis: MZV 0.0436 and SMOOTH_MZV 0.0437 both show as
        0.044; the rule takes the smaller one."""
        a = [R("smooth_mzv", 69.4, 0.56, 0.0437, 13700, peak=2.9),
             R("mzv", 68.4, 0.97, 0.0436, 13700, peak=4.0),
             R("smooth_ei", 67.6, 0.02, 0.0521, 11500, peak=2.8)]
        o, rec = choose(a, fw=a[2])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "mzv")
        a[1].smoothing = 0.0438
        o, rec = choose(a, fw=a[2])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "smooth_mzv")

    def test_zv_is_never_a_candidate(self):
        rs = [R("zv", 44.0, 0.1, 0.05, 9000, peak=1.0),
              R("smooth_zv", 44.0, 0.1, 0.06, 8000, peak=1.0),
              R("mzv", 44.0, 0.1, 0.11, 5000, peak=1.0)]
        o, rec = choose(rs, fw=rs[2])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "mzv")

    def test_a_fit_without_a_figure_is_not_a_candidate(self):
        rs = [R("mzv", 44.0, 0.1, 0.05, 9000, peak=None),
              R("ei", 50.0, 0.1, 0.12, 5000, peak=2.0)]
        o, rec = choose(rs, fw=rs[1])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "ei")


class OnTheLine(unittest.TestCase):
    """Least smoothing at 5 % or less; up to half a point above it only when
    no fit gets there."""

    def test_alone_on_the_line_is_taken_and_says_so(self):
        rs = [R("smooth_ei", 37.8, 0.26, 0.1666, 3600, peak=5.1),
              R("smooth_mzv", 32.0, 0.51, 0.2057, 2900, peak=10.8),
              R("smooth_zvd_ei", 45.0, 0.2, 0.25, 2400, peak=9.0)]
        o, rec = choose(rs, fw=rs[2])
        row = tp.rec_row(o, rec)
        self.assertEqual(row["shaper"], "smooth_ei")
        self.assertEqual(row["why"], "SMOOTH_EI leaves 5.1 % at the main peak, on the "
                                     "5 % line, and rounds corners least.")
        tp.one_sentence(self, row["why"])

    def test_the_least_smoothing_at_the_line_or_under_it(self):
        """Never more smoothing for a lower figure: the owner's decision,
        "least smoothing"."""
        for p, want in ((4.6, "mzv"), (5.0, "mzv"), (5.1, "ei"), (5.4, "ei")):
            rs = [R("mzv", 44.0, 1.0, 0.100, 6000, peak=p),
                  R("ei", 52.0, 0.5, 0.130, 4600, peak=1.0),
                  R("smooth_zvd_ei", 45.0, 0.2, 0.25, 2400, peak=0.3)]
            o, rec = choose(rs, fw=rs[2])
            row = tp.rec_row(o, rec)
            self.assertEqual(row["shaper"], want, p)
            self.assertIn("smooths least of the fits at 5 % or less", row["why"])
            if want == "ei":
                self.assertEqual(rec["steps"][0]["why"],
                                 "MZV 44.0 Hz leaves %.1f %% at the main peak, above 5 %%" % p)

    def test_over_the_zone_is_not_good_enough(self):
        rs = [R("mzv", 44.0, 1.0, 0.100, 6000, peak=5.6),
              R("ei", 52.0, 0.5, 0.130, 4600, peak=4.6),
              R("smooth_zvd_ei", 45.0, 0.2, 0.25, 2400, peak=0.3)]
        o, rec = choose(rs, fw=rs[2])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "ei")


class KalicosOwnPick(unittest.TestCase):
    def rows(self):
        return [R("mzv", 68.4, 0.97, 0.0436, 13700, peak=4.0),
                R("smooth_mzv", 69.4, 0.56, 0.0437, 13700, peak=2.9),
                R("ei", 81.0, 0.13, 0.0503, 11900, peak=2.8),
                R("smooth_ei", 67.6, 0.02, 0.0521, 11500, peak=2.8),
                R("smooth_zvd_ei", 72.4, 0.12, 0.0699, 8600, peak=0.0),
                R("smooth_si", 67.7, 0.01, 0.0547, 11000, peak=2.4),
                R("smooth_zv", 74.8, 3.49, 0.0330, 20100, peak=4.7)]

    def test_it_is_the_more_robust_row(self):
        rs = self.rows()
        o, rec = choose(rs, fw=rs[3])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "mzv")
        rob = main(o, "robust")
        self.assertEqual((rob["shaper"], rob["freq"]), ("smooth_ei", 67.6))
        self.assertEqual(rob["why"], "Kalico's own choice: leaves 2.8 % at the main "
                                     "peak; more smoothing.")
        tp.one_sentence(self, rob["why"])
        self.assertIsNone(rob["caution"])
        self.assertEqual(rec["robust_id"], rob["id"])
        self.assertIn("Best score (Kalico's figure, with the measured damping)", rob["also"])

    def test_it_keeps_its_caution_when_kalico_says_little_about_the_type(self):
        for i, name in ((4, "SMOOTH_ZVD_EI"), (5, "SMOOTH_SI")):
            rs = self.rows()
            o, rec = choose(rs, fw=rs[i])
            rob = main(o, "robust")
            self.assertEqual(rob["shaper"], name.lower())
            self.assertEqual(rob["caution"], "Kalico's documentation says documentation "
                             "and use cases for %s are currently limited." % name)
            self.assertNotIn("Not recommended", rob["caution"])
            self.assertEqual(rob["tier"], "main")

    def test_a_type_marked_not_recommended_is_never_moved_to(self):
        """The test signal with resonances at 44.7 and 134 Hz: SMOOTH_SI 43.1
        (Kalico's pick) smooths less than SMOOTH_2HUMP_EI 42.7. The second
        round recommended it; since the third it is the robust row."""
        rs = [R("smooth_2hump_ei", 42.7, 0.09, 0.1364, 4400, peak=1.5),
              R("smooth_si", 43.1, 0.02, 0.1350, 4400, peak=1.1)]
        for name in ("smooth_si", "smooth_zvd_ei"):
            rs[1] = R(name, 43.1, 0.02, 0.1350, 4400, peak=1.1)
            o, rec = choose(rs, fw=rs[1])
            self.assertEqual(tp.rec_row(o, rec)["shaper"], "smooth_2hump_ei")
            rob = main(o, "robust")
            self.assertEqual((rob["shaper"], rob["why"]), (
                name, "Kalico's own choice: leaves 1.1 % at the main peak; less smoothing."))
            self.assertIn("currently limited", rob["caution"])

    def test_it_takes_the_rows_place_only_when_it_leaves_no_more_than_a_point_more(self):
        """The step that puts Kalico's own pick in the place of the fit with
        the least smoothing: since the third round only when it leaves no
        more than that one plus 1 point."""
        pick = lambda peak: [R("smooth_2hump_ei", 42.7, 0.09, 0.1364, 4400, peak=2.5),
                             R("smooth_mzv", 44.0, 0.02, 0.1300, 4400, peak=peak)]
        rs = pick(3.5)
        o, rec = choose(rs, fw=rs[1])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "smooth_mzv")
        self.assertTrue(rec["firmware_pick"]["same"])
        # on the line (5.2 %) with 2.7 points more: the other row stays, and
        # Kalico's pick is not called the more robust one either
        rs = pick(5.2)
        o, rec = choose(rs, fw=rs[1])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "smooth_2hump_ei")
        self.assertIsNone(main(o, "robust"))
        self.assertFalse(rec["firmware_pick"]["same"])

    def test_not_when_it_is_not_good_enough(self):
        rs = [R("smooth_2hump_ei", 42.7, 0.09, 0.1364, 4400, peak=1.5),
              R("smooth_si", 60.0, 0.02, 0.0900, 6600, peak=5.6)]
        o, rec = choose(rs, fw=rs[1])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "smooth_2hump_ei")
        self.assertIsNone(main(o, "robust"))      # it leaves 4 points more
        # nothing better: it is offered, and says what it leaves
        rs[0].peak = 5.0
        o, rec = choose(rs, fw=rs[1])
        self.assertEqual(main(o, "robust")["why"],
                         "Kalico's own choice, but this fit leaves 5.6 % at the main peak.")

    def test_never_zv_or_smooth_zv(self):
        for zv in ("zv", "smooth_zv"):
            rs = [R("mzv", 68.4, 0.97, 0.0436, 13700, peak=4.0),
                  R(zv, 70.0, 0.01, 0.0300, 21000, peak=1.0)]
            o, rec = choose(rs, fw=rs[1])
            self.assertEqual(tp.rec_row(o, rec)["shaper"], "mzv")
            self.assertIsNone(main(o, "robust"), zv)
            own = next(x for x in o if x["shaper"] == zv)
            self.assertEqual(own["tier"], "all")
            self.assertIn("Not recommended", own["caution"])

    def test_the_same_row_is_one_row(self):
        rs = [R("mzv", 68.4, 0.97, 0.0436, 13700, peak=4.0),
              R("smooth_ei", 67.6, 0.02, 0.0521, 11500, peak=2.8)]
        o, rec = choose(rs, fw=rs[0])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "mzv")
        self.assertIsNone(main(o, "robust"))
        self.assertTrue(rec["firmware_pick"]["same"])


class NoneGoodEnough(unittest.TestCase):
    def test_kalicos_pick_when_it_is_good_enough(self):
        rs = [R("mzv", 60.0, 1.0, 0.060, 10000, peak=22.0),
              R("smooth_mzv", 30.0, 0.5, 0.230, 2500, peak=9.0),
              R("smooth_si", 43.0, 0.02, 0.135, 4400, peak=3.3)]
        o, rec = choose(rs, fw=rs[2])
        row = tp.rec_row(o, rec)
        self.assertEqual(row["shaper"], "smooth_si")
        self.assertEqual(row["why"], "No listed type gets to 5 % at the main peak; "
                                     "Kalico's own choice leaves 3.3 %.")
        tp.one_sentence(self, row["why"])
        self.assertIn("currently limited", row["caution"])
        self.assertIsNone(main(o, "robust"))

    def test_otherwise_the_least_at_the_main_peak_and_a_mechanical_cause(self):
        rs = [R("mzv", 60.0, 1.0, 0.060, 10000, peak=22.0),
              R("smooth_mzv", 30.0, 0.5, 0.230, 2500, peak=9.0),
              R("smooth_2hump_ei", 40.0, 0.5, 0.150, 4000, peak=7.2),
              R("smooth_si", 43.0, 0.02, 0.135, 4400, peak=8.0)]
        o, rec = choose(rs, fw=rs[3])
        row = tp.rec_row(o, rec)
        self.assertEqual(row["shaper"], "smooth_2hump_ei")
        self.assertEqual(row["why"], "No fit gets to 5 % at the main peak (SMOOTH_2HUMP_EI: "
                                     "7.2 %); look for a mechanical cause.")
        tp.one_sentence(self, row["why"])
        self.assertTrue(rec["peak"]["lot"])
        self.assertIn("leaves 7.2 % at the main peak", rec["peak"]["text"])
        self.assertNotIn("vibration overall", rec["peak"]["text"])
        rob = main(o, "robust")
        self.assertEqual(rob["shaper"], "smooth_si")
        self.assertIn("but this fit leaves 8.0 % at the main peak", rob["why"])

    def test_kalicos_pick_can_be_the_least(self):
        rs = [R("mzv", 60.0, 1.0, 0.060, 10000, peak=22.0),
              R("smooth_mzv", 30.0, 0.5, 0.230, 2500, peak=9.0),
              R("smooth_si", 43.0, 0.02, 0.135, 4400, peak=6.0)]
        o, rec = choose(rs, fw=rs[2])
        row = tp.rec_row(o, rec)
        self.assertEqual(row["shaper"], "smooth_si")
        self.assertIn("look for a mechanical cause", row["why"])
        tp.one_sentence(self, row["why"])

    def test_nothing_can_be_judged(self):
        rs = [R("mzv", 60.0, 1.0, 0.060, 10000, peak=None),
              R("smooth_ei", 43.0, 0.02, 0.135, 4400, peak=None)]
        o, rec = choose(rs, fw=rs[1])
        row = tp.rec_row(o, rec)
        self.assertEqual(row["shaper"], "smooth_ei")
        self.assertEqual(row["why"], "The fits could not be judged at the main peak "
                                     "here; this is Kalico's own choice.")
        self.assertIsNone(rec["peak"]["left_pct"])


class ReachesMaxAccel(unittest.TestCase):
    def rows(self, best):
        return [R("mzv", 68.4, 0.97, 0.0436, 13700, peak=4.0),
                R("mzv", 82.6, 5.29, 0.0310, 20000, peak=best),
                R("mzv", 90.0, 4.00, 0.0280, 23000, peak=best + 6.),
                R("smooth_ei", 67.6, 0.02, 0.0521, 11500, peak=2.8)]

    def test_offered_when_it_leaves_ten_percent_or_less(self):
        rs = self.rows(8.2)
        o, rec = choose(rs, fw=rs[3], accel=20000., picks=[rs[0]])
        acc = main(o, "max_accel")
        self.assertEqual((acc["shaper"], acc["freq"]), ("mzv", 82.6))
        self.assertEqual(acc["why"], "MZV set higher: reaches 20,000 mm/s\u00b2, leaves "
                                     "8.2 % at the main peak.")
        tp.one_sentence(self, acc["why"])
        self.assertEqual(rec["max_accel_id"], acc["id"])
        self.assertNotIn("none is offered", rec["text"])

    def test_chosen_by_the_main_peak_not_by_the_score(self):
        """The fit with the better score (90 Hz, 4.00) leaves more at the
        main peak; before, the score chose."""
        rs = self.rows(8.2)
        o, rec = choose(rs, fw=rs[3], accel=20000., picks=[rs[0]])
        self.assertEqual(main(o, "max_accel")["freq"], 82.6)
        o, rec = choose(rs, fw=rs[3], accel=20000., picks=[rs[0]],
                        policy=shaper_pick.default_policy())
        self.assertEqual(main(o, "max_accel")["freq"], 90.0)

    def test_not_offered_above_ten_percent_and_a_sentence_says_so(self):
        rs = self.rows(11.5)
        o, rec = choose(rs, fw=rs[3], accel=20000., picks=[rs[0]])
        self.assertIsNone(main(o, "max_accel"))
        self.assertIsNone(rec["max_accel_id"])
        self.assertFalse(rec["reaches_accel"])
        self.assertTrue(rec["text"].endswith(
            "That only matters for moves that accelerate harder than 13,700 mm/s\u00b2. "
            "No MZV fit that reaches 20,000 mm/s\u00b2 leaves 10 % or less at the main "
            "peak (the best leaves 11.5 %), so none is offered."), rec["text"])
        self.assertIn("MZV 68.4 Hz allows up to 13,700 mm/s\u00b2", rec["text"])

    def test_exactly_ten_is_offered(self):
        rs = self.rows(10.0)
        o, rec = choose(rs, fw=rs[3], accel=20000., picks=[rs[0]])
        self.assertIsNotNone(main(o, "max_accel"))

    def test_no_fit_reaches_it(self):
        rs = self.rows(8.2)[:1] + self.rows(8.2)[3:]
        o, rec = choose(rs, fw=rs[1], accel=20000.)
        self.assertIsNone(main(o, "max_accel"))
        self.assertTrue(rec["text"].endswith("No MZV fit that was tried reaches it."))

    def test_nothing_when_the_recommended_row_reaches_it(self):
        rs = self.rows(8.2)
        o, rec = choose(rs, fw=rs[3], accel=12000., picks=[rs[0]])
        self.assertIsNone(main(o, "max_accel"))
        self.assertTrue(rec["reaches_accel"])
        self.assertEqual(rec["text"], "")


class _Words(object):
    """search(text): a place where the firmware's figure is worded as
    vibration left, or None. "Leaves N %" is only ever said of the main
    peak, of the ringing after a corner or of another resonance (MotionCal's
    own figures), in the same sentence."""

    @staticmethod
    def search(text):
        # "X is on the 5 % line (4.9 % after a corner); Y leaves 2.8 %."
        text = re.sub(r"(% after a corner\)); (\w+) (leaves [\d.]+ %)", r"\1; \2 \3 after a corner", text or "")
        for s in re.split(r"(?<=[.;]) ", text):
            if re.search(r"vibration| under 5 %", s):
                return s
            if re.search(r"leaves? \d", s) and "main peak" not in s \
                    and "after a corner" not in s \
                    and "another resonance" not in s \
                    and not s.rstrip(".").endswith("there"):
                return s
        return None


WORDS = _Words()


class Words(unittest.TestCase):
    """The firmware's figure is a score here: never "leaves N %", never
    "vibration", never held against the 5 % line."""

    def all_rows(self):
        return [R("smooth_zv", 39.2, 3.16, 0.1089, 5500, peak=14.0),
                R("smooth_mzv", 42.0, 0.74, 0.1194, 5000, peak=4.2),
                R("smooth_mzv", 83.8, 10.41, 0.0320, 20000, peak=54.3),
                R("smooth_ei", 32.4, 0.12, 0.2268, 2600, peak=3.5),
                R("smooth_zvd_ei", 45.0, 0.27, 0.1810, 3300, peak=0.3),
                R("mzv", 51.6, 3.45, 0.0770, 7800, peak=15.4),
                R("mzv", 82.8, 10.41, 0.0310, 20100, peak=55.7),
                R("ei", 70.8, 5.00, 0.0658, 9100, peak=24.7)]

    def result(self, accel=20000.):
        rs = self.all_rows()
        picks = [rs[1], rs[5]]
        o, rec = choose(rs, fw=rs[4], accel=accel, picks=picks, peak_hz=43.6)
        return o, rec

    def test_no_row_and_no_sentence_calls_the_score_vibration(self):
        o, rec = self.result()
        texts = [rec["text"], rec["peak"]["text"]] + [s["why"] for s in rec["steps"]]
        for x in o:
            texts += [x["label"], x.get("why") or ""] + list(x["also"])
        for t in texts:
            self.assertIsNone(WORDS.search(t), t)
        self.assertIn("SMOOTH_MZV: its best score", sum((x["also"] + [x["label"]] for x in o), []))
        self.assertIn("Best score (Kalico's figure, with the measured damping)",
                      sum((x["also"] + [x["label"]] for x in o), []))

    def test_the_usual_rule_keeps_its_words(self):
        rs = self.all_rows()
        o, rec = choose(rs, fw=rs[4], accel=20000., picks=[rs[1], rs[5]],
                        policy=shaper_pick.default_policy())
        labels = sum((x["also"] + [x["label"]] for x in o), [])
        self.assertIn("Lowest vibration (Kalico's figure, with the measured damping)", labels)
        self.assertNotIn("rule", rec)
        self.assertFalse(any("score" in t for t in labels))

    def entry(self):
        o, rec = self.result()
        cur = {"shaper": "smooth_mzv", "freq": 43.0, "vibrations_pct": 0.82,
               "smoothing": 0.114, "max_accel": 5300, "at_peak_pct": 3.5}
        return {"axis": "y", "chip": "adxl345", "options": o, "recommend": rec,
                "recommended": {"shaper": "smooth_zvd_ei", "freq": 45.0,
                                "vibrations_pct": 0.27, "smoothing": 0.181,
                                "max_accel": 3300, "at_peak_pct": 0.3},
                "recommended_response": [1., 1.], "freqs": [10., 20.], "psd": [1., 2.],
                "psd_xyz": [[1., 2.]] * 3, "peaks": [{"freq": 43.6, "psd": 2., "rel": 1.,
                                                      "significant": True}],
                "main_peak": 43.6, "damping": 0.062, "design_damping": 0.062,
                "damping_raw": 0.074,
                "damping_detail": {"resolved": True, "zeta": 0.062, "raw": 0.074},
                "at_peak": {"freq": 43.6, "band_pct": 2.0, "damping": 0.062,
                            "design_damping": 0.062},
                "shapers": [{"shaper": "mzv", "freq": 51.6, "vibrations_pct": 3.45,
                             "smoothing": 0.077, "max_accel": 7800, "at_peak_pct": 15.4}],
                "profiles": {}, "excluded": [], "warnings": [], "hints": [],
                "printer_accel": 20000., "max_freq": 202.5, "search_end": 150.,
                "snippet": "[input_shaper]", "current": cur, "health": None,
                "fitted_by": "kalico-smooth", "figure": "score"}

    def test_summary_lines(self):
        e = self.entry()
        lines = runs.summary_lines({}, {"shaper": {"tests": [e]}})
        text = "\n".join(lines)
        self.assertIn("Shaper Y (adxl345): recommended SMOOTH_MZV 42.0 Hz, 4.2% left at "
                      "the main peak (Kalico score 0.74), smoothing 0.119, max_accel "
                      "5000; damping 0.062; now SMOOTH_MZV 43.0 Hz: Kalico score 0.82, "
                      "smoothing 0.114", text)
        self.assertIn("Kalico's own pick is SMOOTH_ZVD_EI 45.0 Hz. MotionCal recommends "
                      "the fit of MZV, EI, 2HUMP_EI, 3HUMP_EI or a smooth version that "
                      "leaves 5 % or less at the main peak with the least smoothing", text)
        self.assertIn("Kalico's figure is a score, not the vibration left", text)
        self.assertNotIn("% vibration", text)
        self.assertNotIn("leaves 5 % vibration or less", text)
        self.assertIn("so none is offered", text)

    def test_report(self):
        e = self.entry()
        html = report_sections.sec_shaper({}, {"shaper": {"tests": [e]}})
        plain = re.sub(r"<[^>]+>", " ", html).replace("&#x27;", "'")
        self.assertIn("<th>Kalico score</th>", html)
        self.assertNotIn("vibrations %", html)
        self.assertIn("left at main peak %", html)
        self.assertIn("0.74", plain)                       # two decimals for a score
        self.assertIn("is Kalico's own figure for comparing shapers", plain)
        self.assertIn("MotionCal does not hold it against the 5 % line", plain)
        self.assertIn("the one with the least smoothing", plain)
        self.assertIn("are MotionCal's own choices", plain)
        self.assertIn("leaves 10 % or less at the main peak", plain)
        self.assertNotIn("recommends the first of MZV", plain)
        self.assertNotIn("lowest vibration by its scoring", plain)
        self.assertIn("More robust", plain)
        self.assertIn("(also Kalico's own pick)", plain)
        # the caution of Kalico's own pick is said once
        self.assertEqual(plain.count("use cases for SMOOTH_ZVD_EI are currently limited"), 1)
        self.assertNotIn("undefined", html)
        self.assertNotIn("None", plain)

    def test_a_result_stored_before_this_reads_as_it_did(self):
        """A Kalico result analysed by 0.40.3 or the first round has no
        "figure" and no "rule": column name, words and rows as before."""
        rs = self.all_rows()
        o, rec = choose(rs, fw=rs[4], accel=20000., picks=[rs[1], rs[5]],
                        policy=shaper_pick.default_policy())
        e = self.entry()
        e.update(options=o, recommend=rec)
        del e["figure"]
        html = report_sections.sec_shaper({}, {"shaper": {"tests": [e]}})
        self.assertIn("<th>vibrations %</th>", html)
        self.assertNotIn("Kalico score", html)
        self.assertIn("recommends the first of MZV", html)
        lines = "\n".join(runs.summary_lines({}, {"shaper": {"tests": [e]}}))
        self.assertIn("recommended MZV 51.6 Hz, 3.5% vibration (15.4% left at the main "
                      "peak)", lines)
        self.assertIn("now SMOOTH_MZV 43.0 Hz: 0.8%, smoothing", lines)
        self.assertFalse(shaper_pick.is_score(e))
        self.assertEqual(shaper_pick.figure_head(e), "vibrations %")

    def test_helpers(self):
        k = {"figure": "score", "fitted_by": "kalico-smooth"}
        self.assertEqual(shaper_pick.figure_head(k), "Kalico score")
        self.assertEqual(shaper_pick.figure_head({"figure": "score"}), "Firmware score")
        self.assertEqual(shaper_pick.figure_head({"figure": "share"}), "vibrations %")
        self.assertEqual(shaper_pick.figure_head(None), "vibrations %")
        self.assertEqual(shaper_pick.figure_cell(k, 0.5), "0.50")
        self.assertEqual(shaper_pick.figure_cell({}, 0.5), "0.5")
        self.assertIsNone(shaper_pick.limited_note("mzv"))
        self.assertIsNone(shaper_pick.limited_note("zv"))


class CurrentSetting(unittest.TestCase):
    """What the printer was set to when the test ran. Kalico reads
    smoother_freq_* first for a smooth type; a printer.cfg can still hold a
    shaper_freq_* from an earlier classic shaper (the real run did)."""

    def test_a_smooth_type_takes_its_smoother_frequency(self):
        meta = {"discovery": {"input_shaper": {
            "shaper_type_x": "mzv", "shaper_freq_x": 69.0, "damping_ratio_x": 0.094,
            "shaper_type_y": "smooth_mzv", "shaper_freq_y": 58.6,
            "smoother_freq_y": 43.0, "damping_ratio_y": 0.067}}}
        self.assertEqual(runs._current_shaper(meta, "y"),
                         {"shaper": "smooth_mzv", "freq": 43.0, "damping": 0.067})
        self.assertEqual(runs._current_shaper(meta, "x"),
                         {"shaper": "mzv", "freq": 69.0, "damping": 0.094})

    def test_each_falls_back_to_the_other_name(self):
        sm = {"discovery": {"input_shaper": {"shaper_type_y": "smooth_ei",
                                             "shaper_freq_y": 40.0}}}
        self.assertEqual(runs._current_shaper(sm, "y")["freq"], 40.0)
        cl = {"discovery": {"input_shaper": {"shaper_type_y": "ei",
                                             "smoother_freq_y": 41.0}}}
        self.assertEqual(runs._current_shaper(cl, "y")["freq"], 41.0)
        both = {"discovery": {"input_shaper": {"shaper_type_y": "ei", "shaper_freq_y": 50.,
                                               "smoother_freq_y": 41.0}}}
        self.assertEqual(runs._current_shaper(both, "y")["freq"], 50.0)
        self.assertIsNone(runs._current_shaper({}, "y"))


class RealAndTestCases(unittest.TestCase):
    """The rule on the figures of the four real Kalico recordings and of the
    test signals with resonances at 50 + 85 Hz and at 44.7 + 134 Hz."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "tests", "data", "shaper_kalico_0410.json")) as f:
            cls.cases = {c["name"]: c for c in json.load(f)["cases"]}

    def run_one(self, c, policy=None):
        mk = lambda v: R(v[0], v[1], v[2], v[3], v[4], peak=v[6], score=v[5])
        picks = [mk(v) for v in c["type_picks"]]
        results = list(picks)
        for v in c["reach"]:
            if not any(r.name == v[0] and abs(r.freq - v[1]) < 0.06 for r in results):
                results.append(mk(v))
        fw = next(r for r in picks if r.name == c["fw_pick"][0]
                  and abs(r.freq - c["fw_pick"][1]) < 0.06)
        return choose(results, fw=fw, accel=c["printer_accel"], picks=picks,
                      policy=policy, peak_hz=c["main_peak"])

    def test_six_cases(self):
        self.assertEqual(len(self.cases), 6)
        for name, c in self.cases.items():
            o, rec = self.run_one(c)
            row = tp.rec_row(o, rec)
            self.assertEqual([row["shaper"], row["freq"], row["at_peak_pct"], row["why"]],
                             c["rec"], name)
            rob = main(o, "robust")
            self.assertEqual(rob and [rob["shaper"], rob["freq"], rob["why"], rob["caution"]],
                             c["robust"], name)
            acc = main(o, "max_accel")
            self.assertEqual(acc and [acc["shaper"], acc["freq"]], c["max_accel"], name)
            self.assertEqual(rec["text"], c["text"], name)
            self.assertLessEqual(row["at_peak_pct"], 5.0, name)
            tp.one_sentence(self, row["why"])

    def test_the_real_run_against_the_investigations_table(self):
        """REPORT.md section 7: X MZV or SMOOTH_MZV at 68 to 69.4 Hz; Y
        (adxl345) SMOOTH_MZV about 42.0; Y (beacon) SMOOTH_2HUMP_EI about
        42.5; "More robust" is Kalico's own pick on all four."""
        want = {"20261219-184856 x adxl345": (("mzv", "smooth_mzv"), 68.0, 69.4, "smooth_ei"),
                "20261219-184856 x beacon": (("mzv", "smooth_mzv"), 68.0, 69.4, "smooth_zvd_ei"),
                "20261219-184856 y adxl345": (("smooth_mzv",), 41.5, 42.5, "smooth_zvd_ei"),
                "20261219-184856 y beacon": (("smooth_2hump_ei",), 42.0, 43.0, "smooth_si")}
        for name, (types, lo, hi, robust) in want.items():
            c = self.cases[name]
            o, rec = self.run_one(c)
            row = tp.rec_row(o, rec)
            self.assertIn(row["shaper"], types, name)
            self.assertTrue(lo <= row["freq"] <= hi, (name, row["freq"]))
            rob = main(o, "robust")
            self.assertEqual(rob["shaper"], robust, name)
            self.assertEqual([rob["shaper"], rob["freq"]], c["fw_pick"], name)
            self.assertGreater(rob["smoothing"], row["smoothing"], name)
            # 20,000 mm/s2 on this printer: no fit of the recommended type
            # that reaches it leaves 10 % or less (11.2 to 54.3 %)
            self.assertIsNone(main(o, "max_accel"), name)
            self.assertIn("so none is offered", rec["text"], name)
            self.assertIn("allows up to", rec["text"], name)
        # the two sensors now agree on Y (0.40.3: 51.6 and 32.0 Hz)
        ya = tp.rec_row(*self.run_one(self.cases["20261219-184856 y adxl345"]))
        yb = tp.rec_row(*self.run_one(self.cases["20261219-184856 y beacon"]))
        self.assertLess(abs(ya["freq"] - yb["freq"]), 1.0)

    def test_what_the_usual_rule_made_of_the_same_rows(self):
        """The first round on the same figures, for the record: Y (adxl345)
        MZV 51.6 Hz, which leaves 15.4 % at the main peak."""
        c = self.cases["20261219-184856 y adxl345"]
        o, rec = self.run_one(c, policy=shaper_pick.default_policy())
        row = tp.rec_row(o, rec)
        self.assertEqual((row["shaper"], row["freq"], row["at_peak_pct"]), ("mzv", 51.6, 15.4))

    def test_two_resonances_at_50_and_85(self):
        """Kalico's MZV sits between the two (56 Hz, 10.2 % of the main peak
        left); 0.40.3 recommended it for its score."""
        c = self.cases["two_50_85"]
        o, rec = self.run_one(c)
        row = tp.rec_row(o, rec)
        self.assertEqual([row["shaper"], row["freq"]], c["report"][:2])   # SMOOTH_EI 52.4
        mzv = next(v for v in c["type_picks"] if v[0] == "mzv")
        self.assertGreater(mzv[6], 10.)
        self.assertLess(mzv[2], 5.)                        # its score looked fine
        self.assertEqual(main(o, "robust")["shaper"], "smooth_mzv")
        o, rec = self.run_one(c, policy=shaper_pick.default_policy())
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "mzv")

    def test_resonances_at_44_7_and_134(self):
        """Every classic fit sits at 110 Hz or above and leaves 22 to 85 % of
        the main peak. The investigation's table names SMOOTH_2HUMP_EI 42.7.
        Kalico's own pick SMOOTH_SI 43.1 leaves no more and smooths less
        (0.1350 against 0.1364), but is a type MotionCal marks "not
        recommended": it is the "More robust" row (second round: it was the
        recommendation)."""
        c = self.cases["two_44.7_134"]
        o, rec = self.run_one(c)
        row = tp.rec_row(o, rec)
        self.assertEqual((row["shaper"], row["freq"]), ("smooth_2hump_ei", 42.7))
        rob = main(o, "robust")
        self.assertEqual((rob["shaper"], rob["freq"]), ("smooth_si", 43.1))
        self.assertIn("less smoothing", rob["why"])
        s2 = next(v for v in c["type_picks"] if v[0] == "smooth_2hump_ei")
        self.assertEqual(s2[:2], c["report"][:2])
        self.assertLess(rob["smoothing"], s2[3])
        self.assertLessEqual(rob["at_peak_pct"], s2[6])
        for v in c["type_picks"]:
            if v[0] in ("mzv", "ei", "2hump_ei", "3hump_ei"):
                self.assertGreater(v[1], 110.)
                self.assertGreater(v[6], 20.)


class StockIsNotTouched(unittest.TestCase):
    """Stock Klipper and Kalico main get the usual rule, and it gives what
    it gave: the stock recordings' rows, and a whole fit."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "tests", "data", "shaper_real_0410.json")) as f:
            cls.data = json.load(f)["tests"]

    def test_the_stock_recordings_rows(self):
        stock = [t for t in self.data if t["firmware"].startswith("klipper")]
        self.assertEqual(len(stock), 4)        # 072517 X, Y and 192748 X, Y
        helper = tp.RealRecordings("test_eight_recordings")
        helper.data = self.data
        for t in stock:
            row, rec = helper.run_one(t)
            key = "%s %s" % (t["run"], t["axis"])
            self.assertEqual([row["shaper"], row["freq"], row["vibrations_pct"],
                              row["smoothing"], row["max_accel"], row["at_peak_pct"]],
                             tp.LESS_SOFT.get((t["run"], t["axis"]), t["rec"]), key)
            self.assertNotIn("rule", rec, key)
            self.assertNotIn("score", row["why"], key)
            # every offered row is one the 0.41.0 first round offered, with
            # the same figures
            mk = lambda v: R(v[0], v[1], v[2], v[3], v[4], peak=v[6], score=v[5])
            picks = [mk(v) for v in t["type_picks"]]
            results = list(picks)
            for v in t["rows"]:
                if not any(r.name == v[0] and abs(r.freq - v[1]) < 0.06 for r in results):
                    results.append(mk(v))
            fw = next(r for r in results if r.name == t["fw_pick"][0]
                      and abs(r.freq - t["fw_pick"][1]) < 0.06)
            o, _rec = tp.choose(results, fw=fw, accel=t["printer_accel"],
                                who=t["who"], picks=picks)
            was = {(v[0], v[1]): v for v in t["rows"]}
            for x in o:
                v = was[(x["shaper"], x["freq"])]
                self.assertEqual([x["vibrations_pct"], x["smoothing"], x["max_accel"],
                                  x["at_peak_pct"]], [v[2], v[3], v[4], v[6]], key)
                self.assertNotIn("score", x["label"], key)
                self.assertIsNone(x["caution"] if x["tier"] == "main" else None, key)

    @unittest.skipUnless(have(KLIPPER) and tp.HAVE_KLIPPER, "Klipper not available")
    def test_a_whole_fit_on_stock_klipper(self):
        """The first round's two-resonance signal through the real fit: the
        policy stock Klipper gets is the usual one, and the result is the
        same as with the usual policy handed in."""
        case = tp.TwoResonances
        case.setUpClass()
        kf = tp.td.kfit()
        if kf.flavour() != "klipper":
            self.skipTest("another firmware is loaded in this process")
        self.assertFalse(kf.velocity_estimate())
        a = shaper_fit.fit(kf, kf.psd(case.t, case.xyz), sweep_max=135., scv=5.,
                           printer_accel=10000.)
        b = shaper_fit.fit(kf, kf.psd(case.t, case.xyz), sweep_max=135., scv=5.,
                           printer_accel=10000., policy=shaper_pick.default_policy())
        self.assertEqual(a["figure"], "share")
        self.assertEqual(a["options"], b["options"])
        self.assertEqual(a["recommend"], b["recommend"])
        self.assertNotIn("rule", a["recommend"])
        row = next(o for o in a["options"] if o["id"] == a["recommend"]["id"])
        self.assertEqual(row["shaper"], "3hump_ei")          # as the first round
        self.assertEqual(a["recommend"]["peak"]["moved_from"]["shaper"], "mzv")
        labels = sum(([o["label"]] + o["also"] for o in a["options"]), [])
        self.assertIn("Lowest vibration (Klipper's figure, with the measured damping)", labels)


WHOLE_FIT = '''
import math
import numpy as np
import test_shaper_damping as td
from motioncal.analysis import shaper_fit
fs = 3200.
rng = np.random.RandomState(0)
t = np.arange(0., 130., 1. / fs)
f = 5. + t
a = 60. * f * np.sin(2. * math.pi * (5. * t + 0.5 * t * t))
y = td.respond(a, fs, [(50., 0.06, 0.55), (85., 0.08, 0.33)], bilinear=True)
xyz = np.column_stack([y, 0.15 * y, np.full(len(y), 9810.)])
xyz = xyz + rng.normal(0., 300., xyz.shape)
kf = shaper_fit.KlipperFit(TREE)
r = shaper_fit.fit(kf, kf.psd(t, xyz), sweep_max=135., scv=5., printer_accel=10000.)
keep = ("id", "shaper", "freq", "vibrations_pct", "smoothing", "max_accel", "at_peak_pct",
        "after_corner_pct", "role", "tier", "why", "label", "also", "caution", "group")
print(json.dumps({"figure": r["figure"], "fitted_by": r["fitted_by"],
                  "main": r["main_peak"]["freq"], "recommend": r["recommend"],
                  "fw": r["recommended"],
                  "shapers": r["shapers"], "after_corner": r["after_corner"],
                  "options": [{k: o.get(k) for k in keep} for o in r["options"]]}))
'''


@unittest.skipUnless(have(KALICO), "Kalico bleeding edge not available")
class AWholeFitOnKalico(unittest.TestCase):
    """A test signal with resonances at 50 and 85 Hz through the real fit of
    Kalico bleeding edge, in a process of its own."""

    @classmethod
    def setUpClass(cls):
        cls.r = in_process(KALICO, WHOLE_FIT)

    def test_it_is_judged_by_what_it_leaves_after_a_corner(self):
        r = self.r
        self.assertEqual((r["figure"], r["fitted_by"]), ("score", "kalico-smooth"))
        self.assertAlmostEqual(r["main"], 50., delta=1.6)
        rec = r["recommend"]
        self.assertEqual(rec["rule"], "least_smoothing")
        row = next(o for o in r["options"] if o["id"] == rec["id"])
        self.assertLessEqual(row["after_corner_pct"], 5.5)
        self.assertEqual(row["role"], "recommended")
        self.assertIn("after a corner", row["why"])
        spots = r["after_corner"]["peaks"]
        self.assertEqual([round(p["freq"] / 5.) * 5 for p in spots], [50, 85])
        self.assertAlmostEqual(sum(p["weight"] for p in spots), 1., places=6)
        self.assertEqual([p["main"] for p in spots], [True, False])
        listed = ("mzv", "smooth_mzv", "ei", "smooth_ei", "2hump_ei", "smooth_2hump_ei",
                  "3hump_ei")
        good = [s for s in r["shapers"] if s["shaper"] in listed
                and s["after_corner_pct"] <= 5.5]
        own = r["fw"]
        if [row["shaper"], row["freq"]] != [own["shaper"], own["freq"]]:
            # the least smoothing of the good fits of the listed types, or
            # the next one when that leaves a full point less
            least = min(good, key=lambda s: s["smoothing"])
            self.assertTrue(row["smoothing"] == least["smoothing"] or
                            row["after_corner_pct"] <= least["after_corner_pct"] - 1.)
            rob = next((o for o in r["options"] if o["role"] == "robust"), None)
            if rob is not None:
                self.assertEqual([rob["shaper"], rob["freq"]], [own["shaper"], own["freq"]])
                self.assertIn("Kalico's own choice", rob["why"])
        # Kalico's classic MZV sits between the two resonances
        mzv = next(s for s in r["shapers"] if s["shaper"] == "mzv")
        self.assertGreater(mzv["freq"], 53.)
        self.assertGreater(mzv["after_corner_pct"], 6.)
        self.assertNotEqual(row["shaper"], "mzv")

    def test_the_words(self):
        r = self.r
        texts = [r["recommend"]["text"], r["recommend"]["peak"]["text"]]
        for o in r["options"]:
            texts += [o["label"], o["why"] or ""] + o["also"]
        for t in texts:
            self.assertIsNone(WORDS.search(t), t)
        self.assertTrue(any(t.startswith("Best score (Kalico") for t in texts))


if __name__ == "__main__":
    unittest.main()
