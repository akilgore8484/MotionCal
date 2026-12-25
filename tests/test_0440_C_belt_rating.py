"""0.44.0, finding 38: the new belt rating (headline) beside the old
compatibility score, which stays exactly as before."""
import importlib.util
import os
import unittest

import numpy as np

from motioncal.analysis import belts

HERE = os.path.dirname(os.path.abspath(__file__))
OLD = "/home/claude/build046/repo.0.43.1/motioncal/analysis/belts.py"
F = np.arange(0., 1600., 1.5625)


def curve(modes, power=1., seed=0, noise=0.01):
    """Power spectrum of a belt path: damped resonances (Hz, damping, gain)
    under a drive that rises with frequency, with a little noise."""
    h = np.zeros(len(F), complex)
    for f0, z, g in modes:
        h += g * f0 * f0 / (f0 * f0 - F * F + 2j * z * f0 * F)
    p = power * np.abs(h) ** 2 * (1. + F / 50.)
    rng = np.random.default_rng(seed)
    return p * (1. + noise * rng.standard_normal(len(F))) + 1e-3


def rate(ma, mb, reps=2, power_b=1.):
    ra = [(F, curve(ma, seed=10 + k)) for k in range(reps)]
    rb = [(F, curve(mb, power=power_b, seed=20 + k)) for k in range(reps)]
    return belts.combine(ra, rb, fmin=5., fmax=135.)


def two(base, d, z=0.05):
    return ([(base, z, 1.), (104., z, .45)], [(base + d, z, 1.), (104., z, .45)])


class Rating(unittest.TestCase):
    def test_identical_belts_score_100_with_any_number_of_resonances(self):
        modes = [(45., .05, 1.), (70., .05, .8), (95., .05, .7),
                 (118., .05, .6), (28., .05, .6)]
        for n in range(1, 6):
            r = rate(modes[:n], modes[:n])
            self.assertGreaterEqual(r["rating"]["score"], 97, n)
            self.assertEqual(r["rating"]["verdict"], "Excellent")
            t = {x["name"]: x for x in r["rating"]["terms"]}
            self.assertEqual(t["resonances"]["effect"], 0.0)
            self.assertTrue(t["resonances"]["shown_only"])
            self.assertTrue(t["repeatability"]["shown_only"])
            self.assertIsNotNone(t["repeatability"]["value"])

    def test_larger_gap_never_raises_and_thresholds(self):
        last, got = 101., {}
        for d in (0., .5, 1., 1.5, 2., 2.5, 3., 3.5, 4., 4.5, 5., 6., 8.):
            r = rate(*two(60., d))["rating"]
            self.assertLessEqual(r["score"], last + 1e-9, d)
            last = r["score"]
            got[d] = r
        for d in (0., 1., 2.):
            self.assertIn(got[d]["verdict"], ("Excellent", "Good"), d)
        self.assertLess(got[3.5]["score"], got[2.]["score"] - 15)
        self.assertNotEqual(got[3.5]["verdict"], "Excellent")
        for d in (5., 6., 8.):
            self.assertEqual(got[d]["verdict"], "Check tension", d)
            self.assertIn("tension", got[d]["text"])

    def test_moving_both_peaks_together_keeps_the_rating(self):
        for d in (2., 3.5, 5.):
            rs = [rate(*two(b, d))["rating"]
                  for b in (57., 58., 59., 60., 60.5, 61., 62., 63.)]
            s = [r["score"] for r in rs]
            # (a few points come from the peak's width, which grows with its
            # frequency at equal damping; no window edges: 0.43.1 jumped 40)
            # version 2: a gap counts as a share of the frequency, so from
            # 57 to 63 Hz the same gap costs a few points less
            self.assertLessEqual(max(s) - min(s), 7. if d < 5. else 12., (d, s))
            self.assertLessEqual(len(set(r["verdict"] for r in rs)), 2, d)

    def test_level_difference_never_raises(self):
        last = 101.
        for pw in (1., 1.2, 1.5, 2., 3., 5.):
            ma, _ = two(60., 0.)
            r = rate(ma, ma, power_b=pw)["rating"]
            self.assertLessEqual(r["score"], last + 1e-9, pw)
            last = r["score"]
        self.assertLess(last, 80)

    def test_bigger_lone_peak_never_raises(self):
        last = 101.
        for g in (0., .2, .35, .5, .8):
            ma, _ = two(60., 0.)
            mb = ma + ([(82., .05, g)] if g else [])
            r = rate(ma, mb)["rating"]
            self.assertLessEqual(r["score"], last + 1e-9, g)
            last = r["score"]

    def test_runs_disagree_stays(self):
        ma, mb = two(60., 0.)
        ra = [(F, curve(ma, seed=1)), (F, curve([(75., .05, 1.)], seed=2))]
        rb = [(F, curve(mb, seed=3)), (F, curve(mb, seed=4))]
        r = belts.combine(ra, rb, fmin=5., fmax=135.)
        self.assertEqual(r["verdict"], belts.UNSTABLE)
        self.assertIsNone(r["health"])
        self.assertEqual(r["rating"]["verdict"], belts.UNSTABLE)
        self.assertIsNone(r["rating"]["score"])
        t = {x["name"]: x for x in r["rating"]["terms"]}
        self.assertLess(t["repeatability"]["value"], 93.)

    def test_flat_second_run_is_a_dead_sensor(self):
        ma, mb = two(60., 0.)
        ra = [(F, curve(ma, seed=1)), (F, np.zeros(len(F)))]
        rb = [(F, curve(mb, seed=3)), (F, curve(mb, seed=4))]
        r = belts.combine(ra, rb, fmin=5., fmax=135.)
        self.assertEqual(r["rating"]["verdict"], belts.NO_SIGNAL)
        self.assertIn("flat", " ".join(r["notes"]))
        self.assertNotEqual(r["verdict"], belts.UNSTABLE)

    def test_sum_and_terms_shape(self):
        r = rate(*two(60., 3.5))["rating"]
        self.assertEqual([t["name"] for t in r["terms"]],
                         ["similarity", "frequency_gap", "level", "unpaired",
                          "resonances", "repeatability"])
        for t in r["terms"]:
            self.assertLessEqual({"name", "label", "value", "unit",
                                  "effect", "shown_only", "text"}, set(t))
            self.assertLessEqual(t["effect"], 0.)
        self.assertTrue(r["sum"].startswith("100 - "))
        self.assertEqual(r["version"], belts.RATING_VERSION)


class R3(unittest.TestCase):
    """The independent check of this build (R3): gaps beyond the pairing
    limit, a tension gap counted once, lone peaks the other belt has too,
    a spectrum that is not a number."""

    def test_gap_beyond_the_pairing_limit_never_raises(self):
        for base, z in ((110., .1), (100., .15), (90., .2)):
            last = 101.
            for d in (8., 9., 9.5, 10., 10.5, 11., 12., 14., 18.):
                r = rate([(base, z, 1.)], [(base + d, z, 1.)])["rating"]
                self.assertLessEqual(r["score"], last + 1e-9, (base, d))
                last = r["score"]
                if d >= 10.:
                    self.assertEqual(r["verdict"], "Check tension", (base, d))

    def test_a_tension_gap_counts_once(self):
        # (version 2: by its share of the frequency; test_0440_C_belt_v2.py)
        for base in (60., 100.):
            for z in (.03, .05, .1):
                r = rate([(base, z, 1.)], [(base + 2., z, 1.)])["rating"]
                self.assertEqual(r["verdict"], "Excellent", (base, z, r["sum"]))
                r = rate([(base, z, 1.)], [(base + 3., z, 1.)])["rating"]
                self.assertEqual(r["main"], "frequency_gap", (base, z))
        r = rate([(60., .05, 1.)], [(65.5, .05, 1.)])["rating"]
        self.assertEqual(r["verdict"], "Check tension")

    def test_a_lone_peak_the_other_belt_has_costs_little(self):
        ma = [(45., .05, 1.), (70., .05, .8), (95., .05, .7)]
        rb = [(F, curve(ma, seed=20 + k)) for k in range(2)]
        ra = [(F, curve(ma, seed=10 + k)) for k in range(2)]
        r = belts.compare(F, ra[0][1], rb[0][1], fmin=5., fmax=135.)
        axis = belts._axis()
        band = (axis >= 5.) & (axis <= 135.)
        a = np.interp(axis, F, ra[0][1])
        b = np.interp(axis, F, rb[0][1])
        # say A's 45 Hz peak was not found on B: B's curve has it all the same
        lone = [{"belt": "A", "hz": 45., "fine_hz": 45., "height": float(np.interp(45., axis, a)),
                 "rel": 0.8}]
        got = belts.rating(axis, a, b, band, r["similarity"], r["pairs"], lone)
        self.assertGreaterEqual(got["score"], 95)

    def test_not_a_number_is_no_usable_signal(self):
        ma, _ = two(60., 0.)
        bad = np.full(len(F), np.nan)
        r = belts.combine([(F, bad)], [(F, curve(ma))], fmin=5., fmax=135.)
        self.assertEqual(r["rating"]["verdict"], belts.NO_SIGNAL)


class FromRealRuns(unittest.TestCase):
    """Two rules that came from the owner's own belt recordings."""

    def test_a_gap_in_a_smaller_pair_is_not_a_tension_gap(self):
        # the tallest peaks line up; the second resonance is 4.5 Hz apart
        second = rate([(71., .04, 1.), (93., .04, .6)],
                      [(71.5, .04, 1.), (88.5, .04, .6)])["rating"]
        self.assertNotEqual(second["verdict"], "Check tension")
        self.assertGreaterEqual(second["score"], 65)
        self.assertIn("tallest peaks", second["text"])
        self.assertFalse(second["gap_on_main_pair"])
        # the same gap in the tallest pair costs more and is a tension gap
        first = rate([(71., .04, .6), (93., .04, 1.)],
                     [(71.5, .04, .6), (88.5, .04, 1.)])["rating"]
        self.assertLess(first["score"], second["score"])
        self.assertTrue(first["gap_on_main_pair"])
        self.assertIn("tension", first["text"])

    def test_a_peak_cut_off_by_the_end_of_the_sweep_is_not_scored(self):
        base = [(70., .04, 1.)]
        edge = rate(base + [(134., .01, .15)], base + [(134., .01, .3)])["rating"]
        t = {x["name"]: x for x in edge["terms"]}
        self.assertIn("whole sweep", t["level"]["text"])
        inside = rate(base + [(110., .01, .15)], base + [(110., .01, .3)])["rating"]
        t = {x["name"]: x for x in inside["terms"]}
        self.assertIn("110 Hz", t["level"]["text"])
        self.assertLess(inside["score"], edge["score"] - 5)


@unittest.skipUnless(os.path.exists(OLD), "0.43.1 copy not here")
class OldScoreUnchanged(unittest.TestCase):
    def test_health_and_verdict_as_in_0431(self):
        spec = importlib.util.spec_from_file_location("old_belts", OLD)
        old = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(old)
        for base, d in ((60., 0.), (60., 3.5), (60.5, 3.5), (57., 5.), (60., 8.)):
            ma, mb = two(base, d)
            ra = [(F, curve(ma, seed=10 + k)) for k in range(2)]
            rb = [(F, curve(mb, seed=20 + k)) for k in range(2)]
            new = belts.combine(ra, rb, fmin=5., fmax=135.)
            was = old.combine(ra, rb, fmin=5., fmax=135.)
            self.assertEqual(new["health"], was["health"])
            self.assertEqual(new["verdict"], was["verdict"])
            self.assertEqual(new["arithmetic"], was["arithmetic"])


if __name__ == "__main__":
    unittest.main()
