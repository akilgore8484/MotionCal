"""0.41.0: what a shaper leaves at the main peak, the 5 % line that is not a
cliff, the main-peak rule, and peaks above the swept range.

The rule is tested on stand-in results with made-up numbers (as
test_shaper_options.py), on the report's two-resonance test signal through
the real fit, and on the numbers of the owner's eight real recordings
(tests/data/shaper_real_0410.json: derived figures, no recordings).
"""
import copy
import json
import math
import os
import subprocess
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
KLIPPER = os.environ.get("KLIPPER", "/home/claude/ref/klipper")
KALICO = os.environ.get("KALICO_BE", "/tmp/kalico_src/be")
HAVE_KLIPPER = os.path.exists(os.path.join(KLIPPER, "klippy", "extras",
                                           "shaper_calibrate.py"))
HAVE_KALICO = os.path.exists(os.path.join(KALICO, "klippy", "extras",
                                          "shaper_calibrate.py"))

from motioncal import report_sections, runs, shaper_pick   # noqa: E402
from motioncal.analysis import shaper_fit, shapers          # noqa: E402
import test_shaper_damping as td                             # noqa: E402


class R:
    """A fitted result with what it leaves at the main peak (made up)."""
    def __init__(self, name, freq, vib_pct, smoothing, max_accel, peak=None,
                 score=None):
        self.name, self.freq = name, float(freq)
        self.vibrs, self.smoothing = vib_pct / 100., float(smoothing)
        self.max_accel = float(max_accel)
        self.peak = peak
        self.score = float(score if score is not None
                           else self.smoothing * (self.vibrs + 0.01))


def choose(results, fw=None, accel=None, who="Klipper", picks=None, peaks=True,
           policy=None):
    curves, tp = {}, {}
    for r in results:
        curves.setdefault(r.name, []).append(r)
        tp.setdefault(r.name, r)
    for r in picks or []:
        tp[r.name] = r
    fw = fw or results[0]
    return shaper_fit.choose(
        curves, {"shaper": fw.name, "freq": fw.freq}, accel, who,
        type_picks=tp, at_peak=(lambda r: r.peak) if peaks else None,
        peak_hz=44.7, policy=policy)


def rec_row(o, rec):
    return next(x for x in o if x["id"] == rec["id"])


def one_sentence(test, text, limit=95):
    test.assertLessEqual(len(text), limit, text)
    test.assertTrue(text.endswith("."), text)
    test.assertEqual(text.count(". "), 0, text)


class Figures(unittest.TestCase):
    def test_the_figures_are_the_documented_ones(self):
        self.assertEqual(shaper_pick.TIE_PCT, 0.5)
        self.assertEqual(shaper_pick.PEAK_LOT, 6.0)
        self.assertEqual(shaper_pick.PEAK_MUCH_LESS, 0.5)
        self.assertEqual(shaper_pick.PEAK_BAND_PCT, 2.0)
        self.assertEqual(shaper_pick.PEAK_TIE_BY, 1.0)
        p = shaper_pick.default_policy()
        self.assertIsNone(p["peak_cap"])
        self.assertEqual(p["peak_lot"], 6.0)


class TheLineIsNotACliff(unittest.TestCase):
    """A fit within half a point of 5 % is on the line; what it leaves at
    the main peak decides, not which side of 5.0 it fell on."""

    def pair(self, mzv_pct, mzv_peak):
        return [R("mzv", 37.4, mzv_pct, 0.146, 4300, peak=mzv_peak),
                R("ei", 45.2, 0.9, 0.161, 3900, peak=4.9),
                R("zv", 44.6, 8.5, 0.082, 7700, peak=2.6)]

    def test_same_answer_on_both_sides_when_the_main_peak_is_left(self):
        got = []
        for pct in (4.6, 4.8, 5.0, 5.2, 5.5):
            o, rec = choose(self.pair(pct, 10.2))
            got.append(rec_row(o, rec)["shaper"])
        self.assertEqual(got, ["ei"] * 5)

    def test_same_answer_on_both_sides_when_the_main_peak_is_covered(self):
        got = []
        for pct in (4.6, 4.8, 5.0, 5.2, 5.5):
            o, rec = choose(self.pair(pct, 2.1))
            got.append(rec_row(o, rec)["shaper"])
        self.assertEqual(got, ["mzv"] * 5)

    def test_before_0410_the_side_decided(self):
        o, rec = choose(self.pair(4.8, 10.2), peaks=False)
        self.assertEqual(rec_row(o, rec)["shaper"], "mzv")
        o, rec = choose(self.pair(5.2, 10.2), peaks=False)
        self.assertEqual(rec_row(o, rec)["shaper"], "ei")
        self.assertNotIn("peak", rec)                 # and no new field

    def test_clearly_under_or_over_is_as_before(self):
        o, rec = choose(self.pair(4.5, 2.1))          # 4.5 % is clearly under
        self.assertEqual(rec_row(o, rec)["shaper"], "mzv")
        o, rec = choose(self.pair(5.6, 2.1))          # 5.6 % is over
        self.assertEqual(rec_row(o, rec)["shaper"], "ei")
        self.assertIn("MZV leaves 5.6 %", rec_row(o, rec)["why"])

    def test_the_row_says_what_was_weighed(self):
        o, rec = choose(self.pair(4.8, 10.2))
        row = rec_row(o, rec)
        self.assertEqual(row["why"], "MZV is on the 5 % line (4.8 %) and leaves "
                         "10.2 % at the main peak; EI leaves 4.9 %.")
        one_sentence(self, row["why"])
        self.assertEqual(rec["steps"][0]["from"], "mzv")
        self.assertIn("on the 5 % line", rec["steps"][0]["why"])
        o, rec = choose(self.pair(5.3, 2.1))
        self.assertEqual(rec_row(o, rec)["why"], "MZV leaves 5.3 % vibration here, "
                         "on the 5 % line, and 2.1 % at the main peak.")

    def test_alone_on_the_line_is_recommended(self):
        o, rec = choose([R("mzv", 60., 5.4, 0.06, 9000, peak=3.0),
                         R("ei", 70., 9.0, 0.07, 8000, peak=3.0)])
        row = rec_row(o, rec)
        self.assertEqual(row["shaper"], "mzv")
        self.assertNotIn("No recommended type", row["why"])

    def test_none_fine_takes_the_least_at_the_peak_with_a_margin(self):
        rs = [R("mzv", 37., 4.8, 0.146, 4300, peak=9.0),
              R("ei", 60., 4.9, 0.160, 3900, peak=8.5),      # 0.5 less: not enough
              R("2hump_ei", 80., 3.0, 0.2, 3000, peak=7.5)]  # 1.5 less than MZV
        o, rec = choose(rs)
        self.assertEqual(rec_row(o, rec)["shaper"], "2hump_ei")
        rs[2].peak = 8.4
        o, rec = choose(rs)
        self.assertEqual(rec_row(o, rec)["shaper"], "mzv")
        self.assertTrue(rec["peak"]["lot"])

    def test_the_two_versions_of_one_type_are_weighed_the_same_way(self):
        # Kalico: the classic 2HUMP_EI sits far above the peak and is on the line
        rs = [R("mzv", 60., 9.0, 0.05, 9000, peak=30.),
              R("ei", 70., 9.0, 0.06, 8000, peak=30.),
              R("2hump_ei", 137.6, 4.8, 0.032, 20100, peak=51.9),
              R("smooth_2hump_ei", 42.5, 0.5, 0.138, 4400, peak=2.7)]
        o, rec = choose(rs, who="Kalico")
        self.assertEqual(rec_row(o, rec)["shaper"], "smooth_2hump_ei")
        self.assertEqual(rec["ladder"][2], "smooth_2hump_ei")


class TheMainPeakCounts(unittest.TestCase):
    def kalico_y(self):
        """The real case (2026-12-19, Kalico, Y, beacon), rounded."""
        return [R("mzv", 91.2, 6.2, 0.026, 24400, peak=59.7),
                R("smooth_mzv", 32.0, 0.5, 0.206, 2900, peak=10.8),
                R("ei", 122.0, 5.4, 0.024, 27100, peak=62.4),
                R("smooth_ei", 37.8, 0.3, 0.167, 3600, peak=5.1),
                R("2hump_ei", 137.6, 4.8, 0.032, 20100, peak=51.9),
                R("smooth_2hump_ei", 42.5, 0.5, 0.138, 4400, peak=2.7),
                R("3hump_ei", 118.0, 2.6, 0.064, 9300, peak=23.4),
                R("smooth_si", 41.3, 0.3, 0.147, 4100, peak=3.3),
                R("smooth_zv", 42.8, 0.9, 0.091, 6600, peak=6.5)]

    def test_a_row_that_leaves_a_lot_gives_way(self):
        rs = self.kalico_y()
        o, rec = choose(rs, fw=rs[7], who="Kalico")
        row = rec_row(o, rec)
        # of the listed types that cover the main peak, the one that smooths least
        self.assertEqual((row["shaper"], row["freq"]), ("smooth_2hump_ei", 42.5))
        self.assertEqual(row["at_peak_pct"], 2.7)
        self.assertEqual(row["why"], "SMOOTH_MZV leaves 10.8 % at the main peak; "
                         "SMOOTH_2HUMP_EI leaves 2.7 % with less smoothing.")
        one_sentence(self, row["why"])
        pk = rec["peak"]
        self.assertEqual(pk["moved_from"], {"shaper": "smooth_mzv", "freq": 32.0,
                                            "at_peak_pct": 10.8, "smoothing": 0.206})
        self.assertFalse(pk["lot"])
        self.assertEqual(pk["left_pct"], 2.7)
        self.assertEqual(pk["text"], "")
        self.assertEqual(rec["steps"][-1]["from"], "smooth_mzv")
        self.assertIn("10.8 % at the main peak (44.7 Hz)", rec["steps"][-1]["why"])
        # 0.40.3 recommended the row that leaves a tenth of the main peak
        o, rec = choose(rs, fw=rs[7], who="Kalico", peaks=False)
        self.assertEqual(rec_row(o, rec)["shaper"], "smooth_mzv")

    def test_the_row_that_shows_it_can_be_done_need_not_be_recommendable(self):
        rs = [r for r in self.kalico_y()
              if r.name not in ("smooth_2hump_ei", "smooth_zv")]
        # only SMOOTH_SI (never recommended) leaves half or less with no more smoothing
        o, rec = choose(rs, fw=rs[-1], who="Kalico")
        self.assertEqual(rec_row(o, rec)["shaper"], "smooth_ei")
        rs = [r for r in rs if r.name != "smooth_si"]
        next(r for r in rs if r.name == "smooth_ei").peak = 5.6   # not half of 10.8
        o, rec = choose(rs, fw=rs[1], who="Kalico")      # nothing shows it: stays
        self.assertEqual(rec_row(o, rec)["shaper"], "smooth_mzv")
        self.assertTrue(rec["peak"]["lot"])
        self.assertIsNone(rec["peak"]["moved_from"])

    def test_equal_smoothing_goes_to_the_earlier_type(self):
        rs = self.kalico_y()
        next(r for r in rs if r.name == "smooth_2hump_ei").smoothing = 0.167
        o, rec = choose(rs, fw=rs[7], who="Kalico")
        self.assertEqual(rec_row(o, rec)["shaper"], "smooth_ei")

    def test_never_more_smoothing_for_this_reason(self):
        """The stand-in must smooth no more. Without one the row stays and a
        line names the row that does better."""
        rs = [R("mzv", 87.6, 10.6, 0.034, 22400, peak=8.5),
              R("ei", 29.0, 5.6, 0.39, 1200, peak=70.),
              R("2hump_ei", 58.2, 4.2, 0.166, 3300, peak=7.3),
              R("2hump_ei", 118.0, 9.9, 0.049, 14900, peak=0.5),
              R("3hump_ei", 54.4, 1.3, 0.296, 1600, peak=1.3)]
        o, rec = choose(rs, accel=12000.)
        row = rec_row(o, rec)
        self.assertEqual((row["shaper"], row["freq"]), ("2hump_ei", 58.2))
        pk = rec["peak"]
        self.assertTrue(pk["lot"])
        self.assertIsNone(pk["moved_from"])
        self.assertEqual(pk["better"]["shaper"], "2hump_ei")
        self.assertEqual(pk["better"]["freq"], 118.0)
        self.assertFalse(pk["better"]["more_smoothing"])
        self.assertEqual(pk["text"], "2HUMP_EI 58.2 Hz leaves 7.3 % at the main peak "
                         "(44.7 Hz). 2HUMP_EI 118.0 Hz leaves 0.5 % there with less "
                         "smoothing, but 9.9 % vibration overall against 4.2 %.")
        self.assertTrue(any(x["id"] == pk["better"]["id"] for x in o))

    def test_a_lot_and_only_rows_with_more_smoothing_do_better(self):
        """Kalico, Y, adxl345 (2026-12-19): stays, and says so."""
        rs = [R("mzv", 51.6, 3.4, 0.077, 7800, peak=15.4),
              R("ei", 70.8, 5.0, 0.066, 9100, peak=24.7),
              R("smooth_ei", 32.4, 0.1, 0.227, 2600, peak=3.5),
              R("2hump_ei", 65.8, 0.8, 0.130, 4600, peak=0.7),
              R("smooth_zvd_ei", 45.0, 0.3, 0.181, 3300, peak=0.3)]
        o, rec = choose(rs, fw=rs[-1], who="Kalico")
        row = rec_row(o, rec)
        self.assertEqual(row["shaper"], "mzv")
        pk = rec["peak"]
        self.assertTrue(pk["lot"])
        self.assertTrue(pk["better"]["more_smoothing"])
        self.assertEqual(pk["better"]["shaper"], "2hump_ei")     # a recommendable type first
        self.assertIn("all smooth more", pk["text"])
        self.assertIn("MZV 51.6 Hz leaves 15.4 % at the main peak (44.7 Hz)", pk["text"])
        # the next type's row is the version that covers the main peak
        rob = next(x for x in o if x["role"] == "robust")
        self.assertEqual(rob["shaper"], "smooth_ei")

    def test_nothing_does_better(self):
        o, rec = choose([R("mzv", 51.6, 3.4, 0.077, 7800, peak=15.4),
                         R("ei", 70.8, 6.0, 0.066, 9100, peak=24.7)])
        self.assertTrue(rec["peak"]["lot"])
        self.assertIsNone(rec["peak"]["better"])
        self.assertIn("No row in the list leaves half of that or less", rec["peak"]["text"])

    def test_under_the_level_nothing_happens(self):
        rs = [R("mzv", 68.4, 1.0, 0.044, 13700, peak=5.9),
              R("smooth_mzv", 72.6, 1.1, 0.046, 13000, peak=1.1),
              R("zv", 74.8, 3.5, 0.033, 20100, peak=1.9),
              R("ei", 81.0, 0.1, 0.050, 11900, peak=2.8)]
        o, rec = choose(rs, who="Kalico")
        self.assertEqual(rec_row(o, rec)["shaper"], "mzv")
        self.assertEqual(rec["peak"], {"freq": 44.7, "left_pct": 5.9, "lot": False,
                                       "moved_from": None, "better": None, "text": ""})

    def test_rows_carry_the_figure_and_other_rows_say_so_when_it_is_a_lot(self):
        rs = [R("mzv", 68.4, 1.0, 0.044, 13700, peak=4.0),
              R("mzv", 82.6, 5.3, 0.031, 20000, peak=11.5),
              R("ei", 137., 4.9, 0.03, 21000, peak=40.)]
        o, rec = choose(rs, accel=20000., who="Kalico")
        for x in o:
            self.assertIn("at_peak_pct", x)
        acc = next(x for x in o if x["role"] == "max_accel")
        self.assertEqual(acc["why"], u"MZV set higher: reaches 20,000 mm/s\u00b2, "
                         "leaves 5.3 % (11.5 % at the main peak).")
        rob = next(x for x in o if x["role"] == "robust")
        self.assertEqual(rob["why"], "EI is the next type in the list, but this "
                         "fit leaves 40.0 % at the main peak.")
        one_sentence(self, acc["why"])
        one_sentence(self, rob["why"])

    def test_without_figures_everything_is_as_0403(self):
        rs = self.kalico_y()
        for r in rs:
            r.peak = None
        o, rec = choose(rs, fw=rs[7], who="Kalico")
        self.assertEqual(rec_row(o, rec)["shaper"], "smooth_mzv")
        self.assertEqual(rec["peak"]["left_pct"], None)
        self.assertFalse(rec["peak"]["lot"])

    def test_a_cap_can_be_put_on_top(self):
        """The hook for a firmware-specific policy: with a cap, a fit that
        leaves more than it at the main peak is never good enough."""
        rs = [R("mzv", 51.6, 3.4, 0.077, 7800, peak=15.4),
              R("smooth_mzv", 42.0, 0.7, 0.119, 5000, peak=3.4),
              R("ei", 70.8, 4.0, 0.066, 9100, peak=24.7),
              R("smooth_ei", 32.4, 0.1, 0.227, 2600, peak=3.5)]
        o, rec = choose(rs, who="Kalico")
        self.assertEqual(rec_row(o, rec)["shaper"], "mzv")
        pol = dict(shaper_pick.default_policy(), peak_cap=12.)
        o, rec = choose(rs, who="Kalico", policy=pol)
        self.assertEqual(rec_row(o, rec)["shaper"], "smooth_mzv")
        self.assertEqual(rec["ladder"][:2], ["smooth_mzv", "smooth_ei"])


class PolicyHooks(unittest.TestCase):
    """The three main rows are each chosen and worded in one named function
    that a firmware's policy can replace."""

    def rows(self):
        return [R("mzv", 51.6, 3.4, 0.077, 7800, peak=15.4),
                R("mzv", 82.8, 10.4, 0.031, 20100, peak=55.7),
                R("smooth_mzv", 42.0, 0.7, 0.119, 5000, peak=3.4),
                R("ei", 70.8, 4.0, 0.066, 9100, peak=24.7),
                R("smooth_zvd_ei", 45.0, 0.3, 0.181, 3300, peak=0.3)]

    def test_defaults_are_the_named_functions(self):
        for n in ("choose_recommended", "choose_robust", "choose_max_accel"):
            self.assertTrue(callable(getattr(shaper_fit, n)), n)
        p = shaper_pick.default_policy()
        self.assertEqual([p[k] for k in ("recommended", "robust", "max_accel")],
                         [None, None, None])
        rs = self.rows()
        o, rec = choose(rs, fw=rs[-1], accel=20000., who="Kalico")
        self.assertEqual(rec_row(o, rec)["shaper"], "mzv")
        acc = next(x for x in o if x["role"] == "max_accel")
        self.assertIn("leaves 10.4 % (55.7 % at the main peak)", acc["why"])

    def test_a_policy_can_replace_each_of_them(self):
        rs = self.rows()
        seen = []

        def recommended(c, pool=None):
            seen.append(pool is not None)
            ok = [(i, r) for i, r in c.flat if c.peak(r) is not None and c.peak(r) <= 5.]
            i, r = min(ok, key=lambda x: c.smoothing(x[1]))
            return {"at": i, "chosen": r, "none_good": False, "weighed": [],
                    "moved_from": None,
                    "why": "%s leaves %.1f %% at the main peak." % (r.name.upper(), c.peak(r))}

        def robust(c, at, chosen):
            fw = next(r for n, r in c.candidates if n == c.firmware_pick["shaper"])
            return fw, "%s's own choice." % c.who

        def max_accel(c, chosen):
            return None                              # not offered

        pol = dict(shaper_pick.default_policy(), recommended=recommended,
                   robust=robust, max_accel=max_accel)
        o, rec = choose(rs, fw=rs[-1], accel=20000., who="Kalico", policy=pol)
        row = rec_row(o, rec)
        self.assertEqual((row["shaper"], row["why"]),
                         ("smooth_mzv", "SMOOTH_MZV leaves 3.4 % at the main peak."))
        rob = next(x for x in o if x["role"] == "robust")
        self.assertEqual((rob["shaper"], rob["why"]), ("smooth_zvd_ei", "Kalico's own choice."))
        self.assertIsNone(next((x for x in o if x["role"] == "max_accel"), None))
        self.assertIsNone(rec["max_accel_id"])
        self.assertEqual(seen, [False, True])        # the list alone, then with the rows
        self.assertEqual(rec["peak"]["left_pct"], 3.4)

    def test_every_row_the_firmware_returned_can_be_asked_for_its_figure(self):
        got = {}

        def recommended(c, pool=None):
            for name, r in c.candidates:
                got[(name, r.freq)] = (c.peak(r), c.smoothing(r), r.max_accel)
            return shaper_fit.choose_recommended(c, pool)
        rs = self.rows()
        choose(rs, fw=rs[-1], who="Kalico",
               policy=dict(shaper_pick.default_policy(), recommended=recommended))
        self.assertEqual(len(got), len(rs))
        self.assertEqual(got[("smooth_zvd_ei", 45.0)], (0.3, 0.181, 3300.))


# 0.42.0: the one of them whose pick was needlessly soft (its 0.41.0 row:
# 2HUMP_EI 58.2 Hz, 4.2 % left, smoothing 0.166 mm)
LESS_SOFT = {("20261218-072517", "y"):
             ["3hump_ei", 132.6, 7.42, 0.0565, 12100, 3.7]}


class RealRecordings(unittest.TestCase):
    """The rule on the figures of the eight real recordings."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "tests", "data", "shaper_real_0410.json")) as f:
            cls.data = json.load(f)["tests"]

    def run_one(self, t, peaks=True):
        mk = lambda v: R(v[0], v[1], v[2], v[3], v[4], peak=v[6], score=v[5])
        picks = [mk(v) for v in t["type_picks"]]
        results = list(picks)
        for v in t["rows"]:
            if not any(r.name == v[0] and abs(r.freq - v[1]) < 0.06 for r in results):
                results.append(mk(v))
        fw = next(r for r in results if r.name == t["fw_pick"][0]
                  and abs(r.freq - t["fw_pick"][1]) < 0.06)
        o, rec = choose(results, fw=fw, accel=t["printer_accel"], who=t["who"],
                        picks=picks, peaks=peaks)
        return rec_row(o, rec), rec

    def test_eight_recordings(self):
        self.assertEqual(len(self.data), 8)
        changed = []
        for t in self.data:
            row, rec = self.run_one(t)
            key = "%s %s %s" % (t["run"], t["axis"], t["chip"])
            soft = LESS_SOFT.get((t["run"], t["axis"]))
            if soft:
                self.assertEqual([row["shaper"], row["freq"]], soft[:2], key)
                self.assertEqual(rec["traded"]["from"]["shaper"], t["rec"][0])
                self.assertEqual(rec["traded"]["from"]["freq"], t["rec"][1])
                continue
            self.assertNotIn("traded", rec, key)
            self.assertEqual([row["shaper"], row["freq"]], t["rec"][:2], key)
            self.assertEqual(row["at_peak_pct"], t["rec"][5], key)
            self.assertEqual((rec["peak"]["moved_from"] or {}).get("shaper"),
                             t["moved_from"], key)
            self.assertEqual(rec["peak"]["lot"], t["lot"], key)
            if row["shaper"] != t["rec_0403"][0]:
                changed.append(key)
                # a changed type must leave less at the main peak, with no
                # more smoothing than the row it replaces
                self.assertLess(row["at_peak_pct"], rec["peak"]["moved_from"]["at_peak_pct"])
                self.assertLessEqual(row["smoothing"], rec["peak"]["moved_from"]["smoothing"])
        self.assertEqual(changed, ["20261221-192748 y adxl345",
                                   "20261219-184856 y beacon"])

    def test_without_the_main_peak_they_are_what_0403_recommended(self):
        for t in self.data:
            row, _rec = self.run_one(t, peaks=False)
            self.assertEqual(row["shaper"], t["rec_0403"][0], t["run"])

    def test_the_corrected_damping_is_lower_by_a_little(self):
        for t in self.data:
            self.assertEqual(t["damping_raw"], t["damping_0403"])
            self.assertLess(t["damping"], t["damping_raw"])
            self.assertGreater(t["damping"], 0.8 * t["damping_raw"])

    def test_stock_klipper_types_change_only_for_a_better_main_peak(self):
        for t in self.data:
            if not t["firmware"].startswith("klipper"):
                continue
            if t["rec"][0] != t["rec_0403"][0]:
                self.assertEqual(t["moved_from"], t["rec_0403"][0])
                was = next(v for v in t["type_picks"] if v[0] == t["rec_0403"][0])
                self.assertGreater(was[6], 2. * t["rec"][5])     # the main peak
                self.assertGreaterEqual(was[3], t["rec"][3])     # smoothing
                self.assertLessEqual(was[4], t["rec"][4])        # max_accel


@unittest.skipUnless(HAVE_KLIPPER, "Klipper not available")
class LeftAtThePeak(unittest.TestCase):
    def test_it_is_the_textbook_figure_of_the_firmwares_own_shaper(self):
        kf = td.kfit()
        for name, freq in (("zv", 50.), ("mzv", 47.), ("ei", 60.), ("2hump_ei", 70.),
                           ("3hump_ei", 95.)):
            for f0, z in ((50., 0.05), (63., 0.1)):
                mine = shaper_fit.left_at_peak(kf, name, freq, 0.07, f0, z,
                                               band_pct=0., points=1)
                sh = kf.defs.init_shaper(name, freq, 0.07)
                # Klipper's own estimate is the same classic expression
                theirs = 100. * float(kf.cal._estimate_shaper(sh, z, np.array([f0]))[0])
                self.assertAlmostEqual(mine, theirs, delta=0.01, msg=(name, f0, z))

    def test_on_and_off_the_resonance(self):
        kf = td.kfit()
        on = shaper_fit.left_at_peak(kf, "mzv", 50., 0.05, 50., 0.05)
        off = shaper_fit.left_at_peak(kf, "mzv", 130., 0.05, 45., 0.05)
        self.assertLess(on, 2.)
        self.assertGreater(off, 50.)
        # a zero-vibration shaper on the resonance leaves nothing exactly there,
        # and a little over the band
        exact = shaper_fit.left_at_peak(kf, "zv", 50., 0.05, 50., 0.05, band_pct=0., points=1)
        band = shaper_fit.left_at_peak(kf, "zv", 50., 0.05, 50., 0.05)
        self.assertLess(exact, 0.1)
        self.assertGreater(band, 1.0)
        self.assertLess(band, 3.0)

    def test_half_a_hertz_does_not_decide_it(self):
        kf = td.kfit()
        for name, freq in (("mzv", 37.4), ("ei", 45.2), ("3hump_ei", 89.2), ("mzv", 44.7)):
            a = shaper_fit.left_at_peak(kf, name, freq, 0.08, 44.7, 0.08)
            b = shaper_fit.left_at_peak(kf, name, freq, 0.08, 45.2, 0.08)
            self.assertLess(abs(a - b), 1.5, (name, freq, a, b))

    def test_unknown_things_give_none_not_an_error(self):
        kf = td.kfit()
        self.assertIsNone(shaper_fit.left_at_peak(kf, "nosuch", 50., 0.05, 50., 0.05))
        self.assertIsNone(shaper_fit.left_at_peak(kf, "mzv", 50., 0.05, None, 0.05))
        self.assertIsNone(kf.impulses("smooth_mzv", 50., 0.05))    # stock has none
        v = shaper_fit.left_at_peak(kf, "mzv", 50., None, 50., None)   # defaults
        self.assertLess(v, 2.)

    def test_impulses_sum_to_one(self):
        a, t = td.kfit().impulses("ei", 60., 0.05)
        self.assertAlmostEqual(float(a.sum()), 1.)
        self.assertEqual(len(a), len(t))
        self.assertAlmostEqual(
            100. * float(shapers.residual_vibration(a, t, np.array([60.]), 0.05)[0]),
            shaper_fit.left_at_peak(td.kfit(), "ei", 60., 0.05, 60., 0.05, 0., 1))


@unittest.skipUnless(HAVE_KALICO, "Kalico bleeding edge not available")
class SmoothShapers(unittest.TestCase):
    """Kalico's smooth shapers are weight curves. One firmware per process
    (KlipperFit keeps the first one it loads), so this runs in its own."""

    def test_smooth_shapers_read_as_kalicos_own_classic_figure(self):
        code = r'''
import sys, json
import numpy as np
sys.path.insert(0, %r)
from motioncal.analysis import shaper_fit
kf = shaper_fit.KlipperFit(%r)
if not hasattr(np, "trapz"):
    np.trapz = np.trapezoid
out = []
for name, freq in (("smooth_mzv", 32.0), ("smooth_ei", 37.8), ("smooth_si", 41.3),
                   ("smooth_2hump_ei", 42.5), ("smooth_zv", 44.2)):
    mine = shaper_fit.left_at_peak(kf, name, freq, 0.07, 44.7, 0.07, band_pct=0., points=1)
    sm = kf.cfg(name).init_func(freq, 0.07)
    theirs = 100. * float(kf.cal_mod.estimate_smoother_old(np, sm, 0.07, np.array([44.7]))[0])
    a, t = kf.impulses(name, freq, 0.07)
    out.append([name, mine, theirs, float(a.sum()), len(a)])
mzv = shaper_fit.left_at_peak(kf, "mzv", 51.6, 0.062, 43.6, 0.062)
print(json.dumps({"rows": out, "mzv": mzv, "flavour": kf.flavour()}))
''' % (ROOT, KALICO)
        p = subprocess.run([sys.executable, "-c", code], stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, universal_newlines=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr[-2000:])
        got = json.loads(p.stdout.strip().splitlines()[-1])
        self.assertEqual(got["flavour"], "kalico-smooth")
        for name, mine, theirs, total, n in got["rows"]:
            # MotionCal reads the curve at 400 points; Kalico integrates it
            self.assertAlmostEqual(mine, theirs, delta=0.25, msg=name)
            self.assertAlmostEqual(total, 1.)
            self.assertEqual(n, 400)
        rows = {r[0]: r[1] for r in got["rows"]}
        # the real case (2026-12-19, Y): the row 0.40.3 recommended against
        # Kalico's own pick, and the classic MZV fit on the other sensor
        self.assertGreater(rows["smooth_mzv"], 9.)
        self.assertLess(rows["smooth_mzv"], 12.)
        self.assertLess(rows["smooth_si"], 4.5)
        self.assertAlmostEqual(got["mzv"], 15.4, delta=0.5)


@unittest.skipUnless(HAVE_KLIPPER, "Klipper not available")
class TwoResonances(unittest.TestCase):
    """The cross-check's case: 44.7 Hz (damping 0.08) and 134 Hz. MotionCal
    0.40.3 read the damping as 0.091 and recommended MZV 37.4 (4.8 %
    overall, a tenth of the main peak left); with the true damping the same
    fit read 5.2 % and it recommended EI. Now the answer must not depend on
    which of the two dampings is used."""

    @classmethod
    def setUpClass(cls):
        fs = 3200.
        rng = np.random.RandomState(0)
        t = np.arange(0., 130., 1. / fs)
        f = 5. + t
        a = 60. * f * np.sin(2. * math.pi * (5. * t + 0.5 * t * t))
        y = td.respond(a, fs, [(44.7, 0.08, 1.), (134., 0.03, 0.19)], bilinear=True)
        xyz = np.column_stack([y, 0.15 * y, np.full(len(y), 9810.)])
        cls.t, cls.xyz = t, xyz + rng.normal(0., 300., xyz.shape)

    def fit(self, damping=None, peaks=True):
        kf = td.kfit()
        r = shaper_fit.fit(kf, kf.psd(self.t, self.xyz), sweep_max=135., scv=5.,
                           printer_accel=10000., damping=damping)
        return r, next(o for o in r["options"] if o["id"] == r["recommend"]["id"])

    def test_same_recommendation_at_both_dampings(self):
        r1, a = self.fit(0.08)
        r2, b = self.fit(0.091)
        r3, c = self.fit()
        mzv = {x["shaper"]: x for x in r1["shapers"]}["mzv"]
        self.assertAlmostEqual(mzv["vibrations_pct"], 5.17, delta=0.05)   # as the report
        mzv2 = {x["shaper"]: x for x in r2["shapers"]}["mzv"]
        self.assertAlmostEqual(mzv2["vibrations_pct"], 4.78, delta=0.05)
        self.assertEqual(a["shaper"], b["shaper"])
        self.assertEqual(a["shaper"], c["shaper"])
        self.assertLess(abs(a["freq"] - b["freq"]), 1.0)
        # and it is a row that covers the main peak with less smoothing than
        # the MZV fit that 0.40.3 took
        for row, r in ((a, r1), (b, r2), (c, r3)):
            self.assertLessEqual(row["at_peak_pct"], shaper_pick.PEAK_LOT)
            self.assertLessEqual(row["vibrations_pct"], 5.0)
            was = {x["shaper"]: x for x in r["shapers"]}["mzv"]
            self.assertGreater(was["at_peak_pct"], 9.)
            self.assertLess(row["smoothing"], was["smoothing"])
            self.assertEqual(r["recommend"]["peak"]["moved_from"]["shaper"], "mzv")

    def test_the_damping_is_now_the_true_one(self):
        r, _row = self.fit()
        self.assertAlmostEqual(r["damping_raw"], 0.091, delta=0.002)      # 0.40.3
        self.assertAlmostEqual(r["damping"], 0.08, delta=0.004)

    def test_every_row_and_type_has_the_figure(self):
        r, _row = self.fit()
        self.assertAlmostEqual(r["at_peak"]["freq"], 44.7, delta=1.6)
        self.assertEqual(r["at_peak"]["band_pct"], 2.0)
        self.assertAlmostEqual(r["at_peak"]["damping"], r["damping"])
        for x in r["options"] + r["shapers"] + [r["recommended"]]:
            self.assertIsInstance(x["at_peak_pct"], float)


class AboveTheSweep(unittest.TestCase):
    """The fit looks up to 1.5 x the sweep's top, as the firmware does, but
    nothing above the top was shaken."""

    def fit(self, bump, sweep_max=135., at=190.):
        from tests import test_shaper_compat as tc
        kf, _calls = tc.make("klipper")

        class Data(tc.Data):
            def __init__(self):
                tc.Data.__init__(self)
                self.psd_sum = self.psd_sum + bump * np.exp(
                    -((self.freq_bins - at) / 4.) ** 2)
        kf.cal.calc_freq_response = lambda name, raw: Data()
        cd = kf.psd(np.arange(10.), np.zeros((10, 3)))
        return shaper_fit.fit(kf, cd, sweep_max=sweep_max, printer_accel=12000.)

    def test_a_peak_above_the_sweep_is_marked(self):
        r = self.fit(0.3)
        got = {round(p["freq"]): p["above_sweep"] for p in r["peaks"]}
        self.assertEqual(got, {60: False, 190: True})
        self.assertEqual(round(r["main_peak"]["freq"]), 60)
        self.assertEqual(r["max_freq"], 202.5)          # the fit's range is unchanged

    def test_it_is_never_the_main_peak_while_one_inside_exists(self):
        r = self.fit(3.0)                               # the largest of all
        self.assertEqual(round(r["main_peak"]["freq"]), 60)
        self.assertEqual(round(r["at_peak"]["freq"]), 60)
        top = max(r["peaks"], key=lambda p: p["psd"])
        self.assertTrue(top["above_sweep"])

    def test_a_peak_at_the_top_of_the_sweep_is_inside(self):
        r = self.fit(0.3, sweep_max=190.)
        self.assertEqual([p["above_sweep"] for p in r["peaks"]], [False, False])

    def test_a_bump_where_the_sweep_stops_is_marked_and_warned_about(self):
        """The real case: "134 Hz" on a sweep that ends at 135 Hz was the
        response still rising, cut off by the end of the sweep."""
        r = self.fit(0.77, at=134.)                    # bins are 1 Hz here
        got = {round(p["freq"]): (p["at_sweep_end"], p["above_sweep"]) for p in r["peaks"]}
        self.assertEqual(got, {60: (False, False), 134: (True, False)})
        w = [x for x in r["warnings"] if "where the sweep stops" in x]
        self.assertEqual(len(w), 1)
        self.assertIn("(135 Hz, 77 % of the main peak)", w[0])
        self.assertIn("higher top frequency", w[0])
        r = self.fit(3.0, at=134.)                     # even when it is the largest
        self.assertEqual(round(r["main_peak"]["freq"]), 60)

    def test_a_peak_the_sweep_passed_through_is_a_peak(self):
        r = self.fit(0.77, at=131.)                    # four bins under the top
        got = {round(p["freq"]): p["at_sweep_end"] for p in r["peaks"]}
        self.assertEqual(got, {60: False, 131: False})
        self.assertFalse([x for x in r["warnings"] if "where the sweep stops" in x])
        r = self.fit(0.08, at=134.)                    # minor: marked, no warning
        self.assertTrue(r["peaks"][-1]["at_sweep_end"])
        self.assertFalse([x for x in r["warnings"] if "where the sweep stops" in x])

    def test_stand_in_firmware_still_gives_everything(self):
        from tests import test_shaper_compat as tc
        for flavour in ("klipper", "kalico", "kalico-smooth"):
            kf, _calls = tc.make(flavour)
            cd = kf.psd(np.arange(10.), np.zeros((10, 3)))
            r = shaper_fit.fit(kf, cd, sweep_max=135., printer_accel=12000.)
            self.assertIn("peak", r["recommend"], flavour)
            self.assertIsNotNone(r["damping"], flavour)
            for o in r["options"]:
                self.assertIn("at_peak_pct", o)


class PageAndReportFields(unittest.TestCase):
    """What runs.py stores and what the report and the summary say, for a
    result of this version and for one from before it."""

    def entry(self):
        rs = TheMainPeakCounts().kalico_y()
        o, rec = choose(rs, fw=rs[7], accel=20000., who="Kalico")
        return {"axis": "y", "chip": "beacon", "options": o, "recommend": rec,
                "recommended": dict(o[3]), "printer_accel": 20000.,
                "damping": 0.0691, "damping_raw": 0.083, "design_damping": 0.0691,
                "damping_detail": {"zeta": 0.0691, "raw": 0.083, "resolved": True,
                                   "method": "model", "window_hz": 2.24,
                                   "width_hz": 7.43, "peak_hz": 43.8},
                "at_peak": {"freq": 44.74, "band_pct": 2.0, "damping": 0.0691,
                            "design_damping": 0.0691},
                "main_peak": 44.74, "warnings": [], "fitted_by": "kalico-smooth",
                "shapers": [dict(x) for x in o[:3]],
                "peaks": [{"freq": 44.7, "psd": 1., "rel": 1., "significant": True,
                           "above_sweep": False},
                          {"freq": 134.2, "psd": .77, "rel": .77, "significant": True,
                           "above_sweep": False, "at_sweep_end": True},
                          {"freq": 186.9, "psd": .09, "rel": .09, "significant": False,
                           "above_sweep": True}]}

    def old(self, e):
        e = copy.deepcopy(e)
        for k in ("damping_raw", "damping_detail", "at_peak", "main_peak"):
            e.pop(k)
        e["recommend"].pop("peak")
        for o in e["options"] + e["shapers"] + [e["recommended"]]:
            o.pop("at_peak_pct", None)
        for p in e["peaks"]:
            p.pop("above_sweep")
            p.pop("at_sweep_end", None)
        e["damping"] = e["design_damping"] = 0.083
        return e

    def report(self, t):
        t = dict(t, freqs=[10., 20.], psd=[1., 2.], recommended_response=[.5, .5],
                 max_freq=202.5, snippet="[input_shaper]", hints=[])
        for o in t["options"]:
            o["response"] = [.1, .2]
        return report_sections.sec_shaper({}, {"shaper": {"tests": [t]}})

    def test_summary_names_the_main_peak(self):
        text = "\n".join(runs.summary_lines({}, {"shaper": {"tests": [self.entry()]}}))
        self.assertIn("Shaper Y: SMOOTH_MZV 32.0 Hz comes first in MotionCal's list but "
                      "leaves 10.8 % at the main peak (44.7 Hz); SMOOTH_2HUMP_EI 42.5 Hz "
                      "leaves 2.7 % there with no more smoothing", text)
        self.assertIn("recommended SMOOTH_2HUMP_EI 42.5 Hz, 0.5% vibration (2.7% left at "
                      "the main peak), smoothing", text)
        self.assertIn("damping 0.069", text)
        text.encode("ascii")                           # plain text for the console

    def test_summary_of_a_narrow_peak_and_of_a_lot(self):
        e = self.entry()
        e["damping_detail"]["resolved"] = False
        e["recommend"]["peak"]["text"] = "MZV 51.6 Hz leaves 15.4 % at the main peak."
        text = "\n".join(runs.summary_lines({}, {"shaper": {"tests": [e]}}))
        self.assertIn("damping 0.069 or less (peak too narrow to measure well)", text)
        self.assertIn("Shaper Y: MZV 51.6 Hz leaves 15.4 % at the main peak", text)

    def test_report_has_the_column_the_rule_and_both_dampings(self):
        html = self.report(self.entry()).replace("&#x27;", "'")
        self.assertIn("left at main peak %", html)
        self.assertEqual(html.count("<th>left at main peak %</th>"), 2)   # rows, every shaper
        self.assertIn("MotionCal's own", html)
        self.assertIn("largest resonance alone (44.7 Hz)", html)
        self.assertIn("Damping ratio 0.069 (from the peak's half-height width with "
                      "the spectrum's own line width taken out; read straight off "
                      "the spectrum: 0.083), used as the shapers' design damping", html)
        self.assertIn("186.9 Hz (above the swept range, not shaken)", html)
        self.assertIn("134.2 Hz (at the end of the swept range, may still be rising)", html)
        self.assertIn("SMOOTH_MZV leaves 10.8 % at the main peak", html)

    def test_report_of_a_narrow_peak(self):
        e = self.entry()
        e["damping_detail"]["resolved"] = False
        html = self.report(e)
        self.assertIn("Damping ratio 0.069 or less (the peak is too narrow to "
                      "measure well", html)

    def test_older_results_show_as_before(self):
        old = self.old(self.entry())
        before = copy.deepcopy(old)
        text = "\n".join(runs.summary_lines({}, {"shaper": {"tests": [old]}}))
        self.assertNotIn("main peak", text)
        self.assertIn("recommended SMOOTH_2HUMP_EI 42.5 Hz, 0.5% vibration, smoothing", text)
        self.assertIn("damping 0.083", text)
        html = self.report(old)
        self.assertNotIn("left at main peak", html)
        self.assertNotIn("Left at main peak", html)
        self.assertIn("Damping ratio 0.083 (half-height width)", html)
        self.assertIn("186.9 Hz (minor)", html)
        self.assertIn("134.2 Hz, 186.9", html)
        for bad in ("None", "nan", "undefined"):
            self.assertNotIn(bad, text)
            self.assertNotIn(">%s<" % bad, html)
        for o in old["options"]:
            o.pop("response", None)
        self.assertEqual(old, before)                  # and nothing is written into it


if __name__ == "__main__":
    unittest.main()
