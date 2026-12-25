"""0.41.0, third round of the input shaper recommendation: every resonance of
the sweep counts where the firmware's own figure is a score, two sensors get
a row Kalico itself does not score badly, and a few lines beside the
recommendation (development notes 0.41.0, SHAPER3; what they answer:
development notes 0.41.0, review-shaper).

* the weights: from the derivation, on spectra with a known answer;
* the rule on stand-in rows;
* a sweep through two resonances with the LOWER one the smaller peak, through
  the real fit of Kalico bleeding edge (a process of its own);
* the owner's real run (tests/data/shaper_ringing_0410.json: derived figures
  of run 20261219-184856, no recordings);
* stock Klipper: the rows and the recommendation are what they were.
"""
import json
import math
import os
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from motioncal import report_sections, runs, shaper_pick       # noqa: E402
from motioncal.analysis import shaper_fit, shapers             # noqa: E402
import test_shaper_kalico as tk                                # noqa: E402
import test_shaper_peak as tp                                  # noqa: E402

R, KALICO, KLIPPER, KALICO_MAIN = tp.R, tk.KALICO, tk.KLIPPER, tk.KALICO_MAIN


def choose(results, fw=None, accel=None):
    """results: R with .peak (main peak) and .corner (all resonances)."""
    curves, t = {}, {}
    for r in results:
        curves.setdefault(r.name, []).append(r)
        t.setdefault(r.name, r)
    fw = fw or results[0]
    return shaper_fit.choose(
        curves, {"shaper": fw.name, "freq": fw.freq}, accel, "Kalico",
        type_picks=t, at_peak=lambda r: r.peak, peak_hz=60.,
        policy=shaper_fit.score_policy(), after_corner=lambda r: r.corner)


def C(name, freq, sm, acc, corner, peak=1.0, score=0.5):
    r = R(name, freq, score, sm, acc, peak=peak)
    r.corner = corner
    return r


def main(o, role):
    return next((x for x in o if x["role"] == role), None)


# ------------------------------------------------------------------ the weights
def sweep_spectrum(modes, df=0.25, top=135.):
    """The height of the normalised spectrum a sweep gives for resonances far
    apart: steps 3 and 4 of the derivation, each mode on its own."""
    f = np.arange(0., 200., df)
    p = np.zeros(len(f))
    for f0, z, g in modes:
        r = f / f0
        p += (g * f) ** 2 / ((1. - r * r) ** 2 + (2. * z * r) ** 2)
    with np.errstate(divide="ignore", invalid="ignore"):
        p = np.where(f > 0, p / (f + 0.1), 0.)
    p[f > top] *= 1e-3
    return f, p


def peaks_of(f, p, top=135.):
    ps = shaper_fit.find_peaks(f, p, 5., 200.)
    for q in ps:
        q["above_sweep"] = q["freq"] > top
        q["at_sweep_end"] = False
    main_ = max((q for q in ps if not q["above_sweep"]), key=lambda q: q["psd"])
    return ps, main_


class Weights(unittest.TestCase):
    def shares(self, modes):
        """What each resonance makes of the ringing after a velocity step:
        g / f, scaled (step 2 of the derivation)."""
        a = np.array([g / f for f, _z, g in modes])
        return a / a.sum()

    def test_they_are_the_shares_of_the_ringing_after_a_corner(self):
        for modes in ([(60., 0.05, 0.5), (110., 0.05, 0.3)],
                      [(36., 0.05, 0.2), (75., 0.05, 0.5)],
                      [(36., 0.04, 0.2), (70., 0.08, 0.5), (120., 0.05, 0.4)]):
            f, p = sweep_spectrum(modes)
            ps, mp = peaks_of(f, p)
            z = shaper_fit.damping_ratio(f, p, mp["freq"])
            got = shaper_fit.ringing_peaks(f, p, ps, mp, z)
            self.assertEqual(len(got), len(modes))
            for a, b in zip(got, self.shares(modes)):
                self.assertAlmostEqual(a["weight"], b, delta=0.05)
            self.assertAlmostEqual(sum(a["weight"] for a in got), 1.)

    def test_a_low_resonance_that_looks_small_can_make_half_of_it(self):
        modes = [(36., 0.06, 0.30), (75., 0.05, 0.60)]
        f, p = sweep_spectrum(modes)
        ps, mp = peaks_of(f, p)
        got = shaper_fit.ringing_peaks(f, p, ps, mp, 0.05)
        self.assertAlmostEqual(mp["freq"], 75., delta=1.)
        self.assertLess(got[0]["rel"], 0.15)
        self.assertGreater(got[0]["weight"], 0.45)

    def test_one_peak_is_the_main_peaks_figure(self):
        f, p = sweep_spectrum([(60., 0.05, 1.)])
        ps, mp = peaks_of(f, p)
        got = shaper_fit.ringing_peaks(f, p, ps, mp, 0.05)
        self.assertEqual([round(a["weight"], 9) for a in got], [1.])
        self.assertAlmostEqual(shaper_fit.left_after_corner([3.2], got), 3.2)

    def test_what_was_not_shaken_does_not_count(self):
        f, p = sweep_spectrum([(60., 0.05, 0.5), (110., 0.05, 0.4)])
        ps, mp = peaks_of(f, p)
        for mark in ("above_sweep", "at_sweep_end"):
            qs = [dict(q) for q in ps]
            other = next(q for q in qs if abs(q["freq"] - 110.) < 2.)
            other[mark] = True
            m = next(q for q in qs if abs(q["freq"] - 60.) < 2.)
            got = shaper_fit.ringing_peaks(f, p, qs, m, 0.05)
            self.assertEqual([round(a["freq"]) for a in got], [round(m["freq"])])

    def test_a_peak_without_a_width_gets_the_main_peaks_damping(self):
        f = np.arange(0., 200., 1.)
        p = np.exp(-((f - 60.) / 4.) ** 2) + 0.5 * np.exp(-((f - 69.) / 4.) ** 2)
        ps, mp = peaks_of(f, p)
        got = shaper_fit.ringing_peaks(f, p, ps, mp, 0.07)
        self.assertEqual(len(got), 2)
        for a in got:
            if not a["measured"]:
                self.assertEqual(a["damping"], 0.07)

    def test_out_of_reach(self):
        spots = [{"freq": 10., "damping": .05, "weight": .8, "main": False},
                 {"freq": 60., "damping": .05, "weight": .2, "main": True}]
        keep, far = shaper_fit.drop_out_of_reach(spots, [[85., 2.], [70., 9.]])
        self.assertEqual([s["freq"] for s in keep], [60.])
        self.assertAlmostEqual(keep[0]["weight"], 1.)
        self.assertEqual([s["freq"] for s in far], [10.])
        keep, far = shaper_fit.drop_out_of_reach(spots, [[85., 2.], [60., 9.]])
        self.assertEqual((len(keep), far), (2, []))
        # the main peak always stays
        spots[0]["main"], spots[1]["main"] = True, False
        self.assertEqual(len(shaper_fit.drop_out_of_reach(
            spots, [[85., 2.], [70., 9.]])[0]), 2)


# --------------------------------------------------------------------- the rule
class TheRule(unittest.TestCase):
    def test_a_row_good_at_the_main_peak_only_is_passed_over(self):
        """The reviewer's 60 + 36 Hz: MZV 58.2 leaves 1.6 % at the main peak
        and a quarter of the ringing."""
        rs = [C("mzv", 58.2, 0.0600, 9000, 24.7, peak=1.6),
              C("ei", 50.4, 0.1300, 4500, 4.1, peak=4.0),
              C("smooth_ei", 38.0, 0.1700, 3500, 2.0, peak=0.5)]
        o, rec = choose(rs, fw=rs[2])
        row = tp.rec_row(o, rec)
        self.assertEqual((row["shaper"], row["after_corner_pct"]), ("ei", 4.1))
        self.assertEqual(row["why"], "EI leaves 4.1 % after a corner and smooths least "
                                     "of the fits at 5 % or less.")
        self.assertEqual(main(o, "robust")["why"],
                         "Kalico's own choice: leaves 2.0 % after a corner; more smoothing.")
        self.assertEqual(rec["steps"][0]["why"],
                         "MZV 58.2 Hz leaves 24.7 % after a corner, above 5 %")
        for r in o:
            self.assertIn("after_corner_pct", r)

    def test_the_same_ladder(self):
        rs = [C("mzv", 60., 0.06, 9000, 4.8), C("ei", 75., 0.07, 8000, 3.9),
              C("2hump_ei", 90., 0.09, 6000, 1.0)]
        o, rec = choose(rs, fw=rs[2])
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "mzv")   # least smoothing
        self.assertIn("4.8 % after a corner and smooths least", tp.rec_row(o, rec)["why"])
        rs[0].corner = 5.2
        self.assertEqual(tp.rec_row(*choose(rs, fw=rs[2]))["shaper"], "ei")

    def test_max_accel_goes_by_it(self):
        rs = [C("mzv", 60., 0.06, 9000, 3.0), C("mzv", 85., 0.03, 20000, 24.8, peak=0.8)]
        o, rec = choose(rs, accel=20000.)
        self.assertIsNone(main(o, "max_accel"))
        self.assertIn("No MZV fit that reaches 20,000 mm/s\u00b2 leaves 10 % or less after a "
                      "corner (the best leaves 24.8 %), so none is offered.", rec["text"])
        rs[1].corner = 9.0
        o, rec = choose(rs, accel=20000.)
        self.assertEqual(main(o, "max_accel")["why"],
                         "MZV set higher: reaches 20,000 mm/s\u00b2, leaves 9.0 % after a corner.")

    def test_none_good_enough(self):
        rs = [C("mzv", 60., 0.06, 9000, 30.0), C("ei", 75., 0.07, 8000, 12.0)]
        o, rec = choose(rs)
        row = tp.rec_row(o, rec)
        self.assertEqual(row["shaper"], "ei")
        self.assertEqual(row["why"], "No fit gets to 5 % after a corner (EI: 12.0 %); look "
                                     "for a mechanical cause.")
        for t in (row["why"],):
            tp.one_sentence(self, t)


class BesideTheRecommendation(unittest.TestCase):
    """The information lines; they change no recommendation."""

    def spots(self):
        return [{"spots": [{"freq": 36., "damping": .06, "weight": .55, "main": False,
                            "significant": False},
                           {"freq": 60., "damping": .06, "weight": .45, "main": True,
                            "significant": True}], "far": []}]

    def rows(self):
        mk = lambda i, n, f, v, sm, tier, left, **k: dict(
            {"id": "o%d" % i, "shaper": n, "freq": f, "vibrations_pct": v, "smoothing": sm,
             "tier": tier, "at_peak_pct": 2.0, "caution": None, "left": left}, **k)
        return [mk(0, "mzv", 58.2, 0.6, 0.060, "main", [47.4, 2.]),
                mk(1, "ei", 50.4, 0.8, 0.130, "main", [8., 3.]),
                mk(2, "3hump_ei", 80., 0.1, 0.120, "all", [2., 1.])]

    def run_it(self, rows, spots=None, score=False):
        rec = {"id": "o0"}
        shaper_fit.notes_on_peaks(rows, rec, spots or self.spots(),
                                  lambda o: [o["left"]], score)
        return rec

    def test_another_resonance_is_named_with_the_row_that_covers_it(self):
        op = self.run_it(self.rows())["other_peak"]
        self.assertEqual((op["freq"], op["left_pct"], op["better"]["id"]), (36.0, 47.4, "o1"))
        self.assertEqual(
            op["text"], "MZV 58.2 Hz leaves 47 % of another resonance, at 36.0 Hz (by MotionCal's "
            "estimate about 55 % of the ringing after a corner comes from it). EI 50.4 Hz covers it better: 8 % is left "
            "there, with more smoothing (0.130 mm against 0.060).")

    def test_a_row_that_is_not_good_enough_is_not_put_forward(self):
        rows = self.rows()[:2]
        rows[1]["vibrations_pct"] = 9.0
        op = self.run_it(rows)["other_peak"]
        self.assertIsNone(op["better"])
        self.assertIn("No other row here covers it and is good enough otherwise.", op["text"])

    def test_nothing_at_ten_percent_or_for_a_peak_that_hardly_counts(self):
        rows = self.rows()
        rows[0]["left"] = [10.0, 2.]
        self.assertEqual(self.run_it(rows), {"id": "o0"})
        s = self.spots()
        s[0]["spots"][0]["weight"] = 0.08
        self.assertEqual(self.run_it(self.rows(), s), {"id": "o0"})
        s[0]["spots"][0]["significant"] = True
        self.assertIn("other_peak", self.run_it(self.rows(), s))

    def test_a_resonance_no_shaper_reaches(self):
        s = self.spots()
        s[0]["far"] = [{"freq": 10.9}]
        t = self.run_it(self.rows(), s)["out_of_reach"]["text"]
        self.assertIn("No fit here covers the resonance at 10.9 Hz: each leaves more than two thirds of it", t)

    def test_what_is_left_out_is_said_with_its_share(self):
        """0.41.0 review: 29.7 Hz under a main peak at 109 Hz. A shaper can cancel 29.7 Hz, so "too low for a
        shaper" was wrong, and the figure of the table leaves out most of the ringing without saying how much."""
        s = self.spots()
        s[0]["far"] = [{"freq": 29.7, "weight": .81}]
        o = self.run_it(self.rows(), s, score=True)["out_of_reach"]
        self.assertEqual((o["freqs"], o["share"]), ([29.7], 0.81))
        self.assertNotIn("too low", o["text"])
        self.assertIn("does not count in the choice or in \"left after a corner\"", o["text"])
        self.assertIn("about 81 % of the ringing after a corner comes from it, and most of that stays", o["text"])
        # a firmware whose own figure decides: that figure does count it
        self.assertNotIn("does not count", self.run_it(self.rows(), s)["out_of_reach"]["text"])

    def entry(self, **cur):
        row = {"id": "o0", "shaper": "smooth_mzv", "freq": 42.0, "after_corner_pct": 4.2,
               "at_peak_pct": 4.0, "smoothing": 0.1194, "vibrations_pct": 0.7}
        c = {"shaper": "smooth_mzv", "freq": 43.0, "after_corner_pct": 3.5, "at_peak_pct": 3.5,
             "smoothing": 0.1139, "vibrations_pct": 0.8}
        c.update(cur)
        return {"options": [row], "recommend": {"id": "o0"}, "figure": "score",
                "after_corner": {"peaks": [1]}, "current": c}

    def test_the_setting_in_use_is_at_least_as_good(self):
        e = self.entry()
        shaper_fit.keep_current(e)
        # 0.44.0 (finding 52): the owner's rule, 0.5 point or 10 % less smoothing
        t = e["recommend"]["keep"]["text"]
        self.assertTrue(t.startswith("SMOOTH_MZV 43.0 Hz, the setting in use when this was "
                                     "measured, is as good: "), t)
        self.assertIn("4.2 % after a corner against 3.5 %", t)
        self.assertTrue(t.endswith("No need to change."), t)
        # a gain under half a point is no reason to change either
        for small in ({"after_corner_pct": 4.3}, {"at_peak_pct": 4.1}, {"smoothing": 0.121},
                      {"at_peak_pct": None}):
            e = self.entry(**small)
            shaper_fit.keep_current(e)
            self.assertIn("keep", e["recommend"], small)
        for no in ({"freq": 42.1}, {"shaper": "zv"}, {"vibrations_pct": None},
                   {"after_corner_pct": 4.8}):
            e = self.entry(**no)
            shaper_fit.keep_current(e)
            self.assertNotIn("keep", e["recommend"], no)
        # stock Klipper: the firmware's figure and the main peak
        e = self.entry(vibrations_pct=0.7)
        e["figure"] = "share"
        del e["after_corner"]
        shaper_fit.keep_current(e)
        self.assertIn("0.7 % of the vibration against 0.7 %", e["recommend"]["keep"]["text"])

    def test_an_upper_bound_stays_one(self):
        e = {"damping": 0.037, "damping_detail": {"resolved": False}}
        self.assertEqual(shaper_pick.damping_words(e), "0.037 or less")
        self.assertEqual(shaper_pick.damping_words({"damping": 0.037}), "0.037")
        s = shaper_fit.snippet("x", {"shaper": "mzv", "freq": 60.}, 0.037, True)
        self.assertEqual(s.splitlines()[-2:], [
            "# damping: 0.037 or less (the peak is too narrow to measure well)",
            "damping_ratio_x: 0.037"])
        self.assertNotIn("#", shaper_fit.snippet("x", {"shaper": "mzv", "freq": 60.}, 0.037))
        b = {"damping": 0.05, "sensors": [{"chip": "a"}, {"chip": "b", "damping_bound": True}]}
        self.assertEqual(shaper_pick.damping_words(b), "0.050 or less")


# ----------------------------------------------------------- which firmware it is
PROBE = '''
from motioncal.analysis import shaper_fit
class NoNames(shaper_fit.KlipperFit):
    def velocity_estimate(self):
        return False
a = shaper_fit.KlipperFit(TREE)
b = NoNames(TREE)
print(json.dumps([a.figure_basis(), a.estimate_behaviour(), b.figure_basis()]))
'''


class ByBehaviour(unittest.TestCase):
    @unittest.skipUnless(tk.have(KALICO), "Kalico bleeding edge not available")
    def test_kalico_bleeding_edge_whatever_things_are_called(self):
        self.assertEqual(tk.in_process(KALICO, PROBE),
                         [["score", "names"], "score", ["score", "behaviour"]])

    def test_stock_klipper_and_kalico_main(self):
        for tree in (KLIPPER, KALICO_MAIN):
            if tk.have(tree):
                self.assertEqual(tk.in_process(tree, PROBE),
                                 [["share", "behaviour"], "share", ["share", "behaviour"]], tree)

    def fake(self, says):
        class Fit(shaper_fit.KlipperFit):
            def __init__(self):
                self._fit_params, self.cal_mod = [], None

            def impulses(self, name, freq, damping=None, points=400):
                A, T = np.array([0.25, 0.5, 0.25]), np.array([0., 0.01, 0.02])
                return A, T

            def ratio(self, name, freq, dr, freqs):
                A, T = self.impulses(name, freq)
                if says is None:
                    raise AttributeError("no such function")
                return shapers.residual_vibration(A, T, np.asarray(freqs), dr) + says
        return Fit()

    def test_near_the_textbook_far_above_it_and_in_between(self):
        self.assertEqual(self.fake(0.001).figure_basis(), ("share", "behaviour"))
        self.assertEqual(self.fake(0.21).figure_basis(), ("score", "behaviour"))
        for unclear in (0.05, None):
            k = self.fake(unclear)
            self.assertEqual(k.figure_basis(), ("score", None))
            p = shaper_fit.policy_for(k)
            self.assertTrue(p["figure_unknown"])
            self.assertEqual(p["rule"], "least_smoothing")


# ------------------------------------------------ whole fits, a low second resonance
LOW_SECOND = '''
import numpy as np
import test_shaper_damping as td
from motioncal.analysis import shaper_fit
kf = shaper_fit.KlipperFit(TREE)
t, xyz = td.recording([(60., 0.08, 1.), (36., 0.06, 0.55)], fs=3155., noise=30., seed=0)
with kf.reuse():
    r = shaper_fit.fit(kf, kf.psd(t, xyz), sweep_max=135., scv=5., printer_accel=10000.)
keep = ("id", "shaper", "freq", "at_peak_pct", "after_corner_pct", "smoothing", "role", "why", "tier")
r["options"] = [{k: o.get(k) for k in keep} for o in r["options"]]
print(json.dumps({"options": r["options"], "recommend": r["recommend"],
    "after": r.get("after_corner"), "ring": r["ringing"]["peaks"], "figure": r["figure"],
    "main": r["main_peak"]["freq"],
    "shapers": r["shapers"]}))
'''


class ALowSecondResonance(unittest.TestCase):
    @unittest.skipUnless(tk.have(KALICO), "Kalico bleeding edge not available")
    def test_kalico(self):
        r = tk.in_process(KALICO, LOW_SECOND)
        self.assertAlmostEqual(r["main"], 60., delta=1.6)
        row = next(o for o in r["options"] if o["id"] == r["recommend"]["id"])
        self.assertLessEqual(row["after_corner_pct"], 5.5)
        self.assertEqual([round(p["freq"] / 4.) * 4 for p in r["after"]["peaks"]], [36, 60])
        # the trap: Kalico's MZV is good at the main peak and leaves a lot
        mzv = next(s for s in r["shapers"] if s["shaper"] == "mzv")
        self.assertLess(mzv["at_peak_pct"], 5.5)
        self.assertGreater(mzv["after_corner_pct"], 10.)
        self.assertNotEqual(row["shaper"], "mzv")

    @unittest.skipUnless(tk.have(KLIPPER), "Klipper not available")
    def test_stock_has_no_new_column(self):
        r = tk.in_process(KLIPPER, LOW_SECOND)
        self.assertEqual((r["figure"], r["after"]), ("share", None))
        self.assertTrue(all(o["after_corner_pct"] is None for o in r["options"]))
        self.assertTrue(all("after_corner_pct" not in s for s in r["shapers"]))
        self.assertEqual(len(r["ring"]), 2)


# ------------------------------------------------------------------- the real run
class TheRealRun(unittest.TestCase):
    """Run 20261219-184856 (the owner's Kalico printer, X and Y with an
    adxl345 and a beacon), as analysed by this version."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "tests", "data", "shaper_ringing_0410.json")) as f:
            d = json.load(f)
        cls.sh = d["shaper"]
        cls.tests = {(t["axis"], t["chip"]): t for t in cls.sh["tests"]}

    def rec(self, e):
        return shaper_pick.recommended_row(e)

    def test_both_sensors_on_y_is_the_beacons_row(self):
        """The review's finding: 2HUMP_EI 65.8 Hz left nearly twice the
        ringing of the beacon card's own row on the beacon's model (8.5
        against 5.9 %); Kalico scores it 16.63 there."""
        b = self.sh["both"]["y"]
        row = self.rec(b)
        self.assertEqual((row["shaper"], row["freq"]), ("smooth_2hump_ei", 42.5))
        own = self.rec(self.tests["y", "beacon"])
        self.assertEqual((own["shaper"], own["freq"]), (row["shaper"], row["freq"]))
        lo = b["recommend"]["left_out"]
        self.assertIn("2HUMP_EI 65.8 Hz (adxl345 0.85, beacon 16.63)", lo["text"])
        self.assertIn("MotionCal's own limit", lo["text"])
        for r in b["options"]:
            if r["tier"] == "main":
                self.assertLessEqual(max(r["figs"]), 5.0)

    def test_the_choosing_gives_these_rows_again(self):
        """choose() on the stored rows: figures, sentence and roles."""
        for ax, b in self.sh["both"].items():
            rows = []
            for s in b["shapers"]:
                r = R(s["shaper"], s["freq"], s["vibrations_pct"], s["smoothing"],
                      s["max_accel"], peak=s["at_peak_pct"], score=s["score"])
                r.corner, r.src = s["after_corner_pct"], s["from"]
                r.barred = max(s["figs"]) > shaper_pick.BOTH_SCORE_MAX
                rows.append(r)
            curves, picks = {}, {}
            for r in rows:
                curves.setdefault(r.name, []).append(r)
                if r.src:
                    picks.setdefault(r.name, [])
                    if not r.barred:
                        picks[r.name].append(r)
            fp = b["recommend"]["firmware_pick"]
            o, rec = shaper_fit.choose(
                curves, fp, b["printer_accel"], "Kalico", type_picks=picks,
                at_peak=lambda r: r.peak, policy=shaper_fit.score_policy(),
                after_corner=lambda r: r.corner)
            row, want = tp.rec_row(o, rec), self.rec(b)
            self.assertEqual((row["shaper"], row["freq"], row["why"]),
                             (want["shaper"], want["freq"], want["why"]), ax)

    def test_every_figure_is_the_worse_of_the_two(self):
        for b in self.sh["both"].values():
            for r in b["shapers"]:
                self.assertEqual(r["after_corner_pct"], max(r["after_corners"]))
                self.assertEqual(r["at_peak_pct"], max(r["at_peaks"]))

    def test_summary_and_report(self):
        lines = runs.summary_lines({}, {"shaper": self.sh})
        text = "\n".join(lines)
        self.assertIn("% left after a corner", text)
        self.assertIn("not considered: 2HUMP_EI", text)
        self.assertNotIn("\u00b2", text)
        for x in lines:
            self.assertIsNone(tk.WORDS.search(x.replace("not the vibration left", "")), x)
        html = report_sections._shaper_both("y", self.sh["both"]["y"])
        for want in ("left after a corner %", "left after a corner %, beacon", "Not considered",
                     "It cannot see a broad resonance hidden under a sharp one", "Current"):
            self.assertIn(want, html)
        for bad in ("None", ">nan<", "undefined"):
            self.assertNotIn(bad, html)


class LastRecommendation(unittest.TestCase):
    """klippy_extras: what the experimental tests are given for an axis."""

    def test_the_answer_for_both_sensors_when_there_is_one(self):
        import ast
        import tempfile
        src = open(os.path.join(ROOT, "klippy_extras", "motioncal.py")).read()
        fn = next(n for c in ast.parse(src).body if isinstance(c, ast.ClassDef)
                  for n in c.body if isinstance(n, ast.FunctionDef)
                  and n.name == "last_recommendation")
        ns = {"os": os, "runs": runs}
        exec(compile(ast.Module([fn], []), "x", "exec"), ns)      # noqa: S102
        row = lambda n, f: {"id": "o0", "shaper": n, "freq": f}
        test = {"axis": "y", "recommended": row("ei", 70.), "options": [row("mzv", 51.6)],
                "recommend": {"id": "o0"}}
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "runs", "20260101-000000")
            os.makedirs(p)

            class Me:
                data_dir = d

            def ask(sh):
                with open(os.path.join(p, "results.json"), "w") as f:
                    json.dump({"shaper": sh}, f)
                return ns["last_recommendation"](Me(), "y")
            self.assertEqual(ask({"tests": [test]})["freq"], 51.6)
            both = {"options": [row("smooth_2hump_ei", 42.5)], "recommend": {"id": "o0"},
                    "recommended": row("smooth_si", 41.3)}
            self.assertEqual(ask({"tests": [test], "both": {"y": both}})["freq"], 42.5)
            self.assertEqual(ask({"tests": [test], "both": {"x": both}})["freq"], 51.6)
            both["recommend"] = {"id": None}
            self.assertEqual(ask({"tests": [test], "both": {"y": both}})["freq"], 51.6)


if __name__ == "__main__":
    unittest.main()
