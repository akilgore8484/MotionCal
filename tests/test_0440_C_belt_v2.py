"""0.44.0, belt rating version 2 (BELT-V2.md): every line under "Must hold",
the reviewer's examples among them, checked numerically with fine sweeps."""
import unittest

import numpy as np

from motioncal.analysis import belts

F = np.arange(0., 1600., 1.5625)
BANDS = ((85, "Excellent"), (70, "Good"), (55, "Acceptable"))


def curve(modes, power=1.):
    """A belt path's power spectrum: damped resonances (Hz, damping, gain),
    no noise, so that a sweep shows the rule and nothing else."""
    h = np.zeros(len(F), complex)
    for f0, z, g in modes:
        h += g * f0 * f0 / (f0 * f0 - F * F + 2j * z * f0 * F)
    return power * np.abs(h) ** 2 * (1. + F / 50.) + 1e-3 * power


def peaks(spec):
    """Resonances whose PEAKS have the given heights: [(Hz, height)]."""
    return [(f0, .05, 2. * .05 * np.sqrt(h / (1. + f0 / 50.))) for f0, h in spec]


def rate(ma, mb, pa=1., pb=1., fmax=135.):
    return belts.combine([(F, curve(ma, pa))], [(F, curve(mb, pb))],
                         fmin=5., fmax=fmax)


def score(ma, mb, pa=1., pb=1., **kw):
    return rate(ma, mb, pa, pb, **kw)["rating"]["score"]


def band_of(n):
    for lim, name in BANDS:
        if n >= lim:
            return name
    return "below"


class ReviewersExamples(unittest.TestCase):
    def test_three_pairs_all_3_hz_apart_is_not_excellent(self):
        for hs in ((1., 1., 1.), (.6, 1., .7), (1., .6, .6), (.5, 1., .5)):
            ma = peaks(zip((45., 75., 110.), hs))
            mb = peaks(zip((48., 78., 113.), hs))
            for x, y in ((ma, mb), (mb, ma)):
                r = rate(x, y)["rating"]
                self.assertNotEqual(r["verdict"], "Excellent", (hs, r["sum"]))
                t = {q["name"]: q for q in r["terms"]}
                # both similarities are there, and aligning took the gap out
                self.assertGreater(t["similarity"]["aligned"],
                                   t["similarity"]["raw"] + 3.)

    def test_a_level_difference_alone_reads_check_the_belts(self):
        m = [(60., .05, 1.), (104., .05, .45)]
        for lv in (5., 10., 100.):
            for pa, pb in ((1., lv), (lv, 1.)):
                r = rate(m, m, pa, pb)["rating"]
                self.assertLess(r["score"], 55, (lv, r["sum"]))
                self.assertEqual(r["verdict"], "Check the belts")
                self.assertEqual(r["main"], "level")
        self.assertLess(score(m, m, 1., 100.), score(m, m, 1., 10.))
        self.assertLess(score(m, m, 1., 10.), score(m, m, 1., 5.))

    def test_levels_that_swap_between_two_runs_get_no_rating(self):
        m = [(60., .05, 1.), (104., .05, .45)]
        r = belts.combine([(F, curve(m, 1.)), (F, curve(m, 5.))],
                          [(F, curve(m, 5.)), (F, curve(m, 1.))],
                          fmin=5., fmax=135.)
        self.assertEqual(r["rating"]["verdict"], "Runs disagree")
        self.assertIsNone(r["rating"]["score"])
        self.assertFalse(r["rated"])
        self.assertIn("level", r["rating"]["text"])
        self.assertIn("5.0x", r["rating"]["text"])
        self.assertFalse(r["stability"]["level_stable"])
        self.assertTrue(r["stability"]["shape_stable"])
        # the same runs at one level are stable and rated
        r = belts.combine([(F, curve(m)), (F, curve(m, 1.2))],
                          [(F, curve(m)), (F, curve(m, 1.1))], fmin=5., fmax=135.)
        self.assertEqual(r["rating"]["score"], 100)

    def test_a_tiny_height_change_does_not_move_the_rating(self):
        got = []
        for h1 in (1.001, 0.999):
            ma = peaks([(60., h1), (100., 1.)])
            mb = peaks([(60., h1), (105., 1.)])
            got.append(rate(ma, mb)["rating"])
        self.assertLessEqual(abs(got[0]["score"] - got[1]["score"]), 1)
        self.assertEqual(got[0]["verdict"], got[1]["verdict"])
        # and nowhere along the way from a small first peak to a tall one
        last = None
        for h1 in np.arange(0.05, 3.0, 0.002):
            s = score(peaks([(60., h1), (100., 1.)]),
                      peaks([(60., h1), (105., 1.)]))
            if last is not None:
                self.assertLessEqual(abs(s - last), 1, h1)
            last = s


class Frequency(unittest.TestCase):
    def one(self, f0, gap):
        return score([(f0, .05, 1.)], [(f0 + gap, .05, 1.)], fmax=200.)

    def test_a_gap_costs_more_at_a_lower_frequency(self):
        self.assertLess(self.one(30., 3.), self.one(60., 3.))
        self.assertLess(self.one(60., 3.), self.one(150., 3.))
        self.assertEqual(belts.gap_equivalent(3., 61.5),
                         3. * 60. / 61.5)
        # the factor is held between a half and two
        self.assertAlmostEqual(belts.gap_equivalent(3., 10.), 6.)
        self.assertAlmostEqual(belts.gap_equivalent(3., 500.), 1.5)

    def test_half_a_hertz_costs_nothing_anywhere_and_there_is_no_step(self):
        for f in (20., 30., 60., 120.):
            self.assertEqual(belts.gap_equivalent(0.5, f), 0.)
            g = np.arange(0., 12., 0.001)
            e = np.array([belts.gap_equivalent(x, f) for x in g])
            self.assertTrue(np.all(np.diff(e) >= 0.))
            self.assertLess(np.max(np.diff(e)), 0.006)
            p = np.array([belts._along(belts.GAP_POINTS, x) for x in e])
            self.assertLess(np.max(np.abs(np.diff(p))), 0.2)

    def test_rank_weight_is_continuous(self):
        rel = np.arange(0., 1.2, 0.0005)
        w = np.array([belts.rank_weight(x) for x in rel])
        self.assertTrue(np.all(np.diff(w) >= -1e-12))
        self.assertLess(np.max(np.diff(w)), 0.004)
        self.assertEqual(belts.rank_weight(0.8), 1.)
        self.assertAlmostEqual(belts.rank_weight(0.5), belts.SECOND_GAP)

    def test_a_larger_gap_never_raises_the_rating(self):
        for f0 in (30., 45., 60., 80., 100.):
            for z in (.03, .05, .1):
                for flip in (False, True):
                    last, low, jump = 101, 101, 0
                    for gap in np.arange(0., 20.01, 0.1):
                        ma = [(f0, z, 1.), (f0 * 1.9, z, .2)]
                        mb = [(f0 + gap, z, 1.), (f0 * 1.9, z, .2)]
                        s = score(mb, ma, fmax=200.) if flip \
                            else score(ma, mb, fmax=200.)
                        # one point: the whole numbers the score is shown
                        # in (the sweep's level reads 1.58x, then 1.57x)
                        self.assertLessEqual(s, low + 1, (f0, z, flip, gap))
                        jump = max(jump, last - s)
                        last, low = s, min(low, s)
                    self.assertLessEqual(jump, 8, (f0, z, flip))

    def test_verdict_words_follow_the_tallest_pairs(self):
        # the tallest pair itself is apart: a tension gap
        r = rate(peaks([(60., 1.), (100., .4)]), peaks([(66., 1.), (100., .4)]))
        self.assertEqual(r["rating"]["verdict"], "Check tension")
        self.assertIn("tension", r["rating"]["text"])
        self.assertNotIn("line up", r["rating"]["text"])
        # only a small pair is apart: never "Check tension", and the words
        # may say that the tallest peaks line up
        r = rate(peaks([(60., 1.), (100., .45)]), peaks([(60., 1.), (109., .45)]))
        self.assertEqual(r["rating"]["main"], "frequency_gap")
        self.assertNotEqual(r["rating"]["verdict"], "Check tension")
        self.assertIn("tallest peaks line up", r["rating"]["text"])
        # two tall pairs, one of them apart: the tallest do NOT all line up
        r = rate(peaks([(50., .9), (100., 1.)]), peaks([(56., .9), (100., 1.)]))
        self.assertNotIn("line up", r["rating"]["text"])
        self.assertEqual(r["rating"]["verdict"], "Check tension")

    def test_the_term_names_the_gap_that_costs_and_the_largest(self):
        # 3 Hz at 45 Hz costs more than 4 Hz at 120 Hz
        r = rate(peaks([(45., 1.), (120., 1.)]), peaks([(48., 1.), (124., 1.)]),
                 fmax=200.)
        t = {q["name"]: q for q in r["rating"]["terms"]}["frequency_gap"]
        self.assertAlmostEqual(t["value"], 3., delta=0.3)
        self.assertAlmostEqual(t["largest_hz"], 4., delta=0.3)
        self.assertIn("largest gap measured is", t["text"])

    def test_a_peak_cut_off_by_the_sweeps_end_does_not_steer_the_alignment(self):
        ma = peaks([(60., 1.), (134., 3.)])
        mb = peaks([(60., 1.), (130., 3.)])
        t = {q["name"]: q for q in rate(ma, mb)["rating"]["terms"]}
        self.assertAlmostEqual(t["similarity"]["shift_hz"], 0., delta=0.3)


class LevelAndLonePeaks(unittest.TestCase):
    def test_a_larger_level_ratio_never_raises_the_rating(self):
        m = [(60., .05, 1.), (104., .05, .45)]
        for flip in (False, True):
            last = 101
            for lv in np.concatenate([np.arange(1., 6., 0.02),
                                      np.arange(6., 200., 1.)]):
                s = score(m, m, lv, 1.) if flip else score(m, m, 1., lv)
                self.assertLessEqual(s, last, (flip, lv))
                self.assertLessEqual(last - s, 4 if lv > 6 else 2, (flip, lv))
                last = s
            self.assertLessEqual(last, 15)

    def test_any_term_of_46_points_means_under_55(self):
        self.assertGreaterEqual(belts._along(belts.LEVEL_POINTS, 4.0), 46.)
        self.assertGreaterEqual(belts._along(belts.LEVEL_POINTS, 1e6), 85.)
        m = [(60., .05, 1.)]
        self.assertLess(score(m, m, 1., 4.01), 55)

    def test_a_taller_lone_peak_never_raises_the_rating(self):
        base = [(60., .05, 1.), (104., .05, .45)]
        for flip in (False, True):
            for at in (40., 82., 120.):
                last = 101
                for g in np.arange(0., 3.0, 0.01):
                    other = base + [(at, .05, g)]
                    s = score(other, base) if flip else score(base, other)
                    self.assertLessEqual(s, last, (flip, at, g))
                    last = s
                self.assertLess(last, 70)


class Symmetry(unittest.TestCase):
    CASES = [([(60., .05, 1.), (104., .05, .45)], [(63., .05, 1.), (104., .05, .45)], 1., 1.),
             ([(45., .04, 1.), (70., .05, .8), (95., .05, .7)],
              [(46., .04, 1.), (74., .05, .8), (95., .05, .5)], 1., 2.2),
             ([(60., .05, 1.), (82., .05, .5)], [(61.5, .05, 1.)], 3., 1.),
             ([(50., .03, 1.)], [(64., .03, 1.)], 1., 1.),
             ([(60., .05, 1.), (100., .05, 1.)], [(60., .05, 1.), (105., .05, 1.)], 1., 1.)]

    def test_swapping_the_belts_gives_the_same_rating(self):
        for ma, mb, pa, pb in self.CASES:
            x, y = rate(ma, mb, pa, pb)["rating"], rate(mb, ma, pb, pa)["rating"]
            self.assertEqual(x["score"], y["score"], (ma, mb))
            self.assertEqual(x["verdict"], y["verdict"])
            self.assertEqual(x["main"], y["main"])

    def test_scaling_both_curves_gives_the_same_rating(self):
        for ma, mb, pa, pb in self.CASES:
            x = rate(ma, mb, pa, pb)["rating"]
            for k in (1e-6, 0.37, 1e5):
                y = rate(ma, mb, pa * k, pb * k)["rating"]
                self.assertEqual((x["score"], x["verdict"], x["main"]),
                                 (y["score"], y["verdict"], y["main"]), k)

    def test_identical_curves_score_100(self):
        ms = [(45., .05, 1.), (70., .05, .8), (95., .05, .7), (118., .05, .6),
              (28., .05, .6)]
        for n in range(1, 6):
            r = rate(ms[:n], ms[:n])["rating"]
            self.assertEqual((r["score"], r["verdict"]), (100, "Excellent"))


class OneNumber(unittest.TestCase):
    def test_the_number_and_the_band_always_agree(self):
        seen = set()
        for gap in np.arange(0., 9., 0.02):
            for lv in (1., 1.4, 1.9):
                r = rate([(60., .05, 1.)], [(60. + gap, .05, 1.)], 1., lv)["rating"]
                self.assertIsInstance(r["score"], int)
                want = band_of(r["score"])
                if want == "below":
                    self.assertIn(r["verdict"], ("Check tension", "Check the belts"))
                else:
                    self.assertEqual(r["verdict"], want, r["score"])
                # 0.44.1: "= 96" or "= 96.2, rounded to 96"
                self.assertTrue(r["sum"].endswith("= %d" % r["score"])
                                or r["sum"].endswith(", rounded to %d"
                                                     % r["score"]), r["sum"])
                seen.add(r["score"])
        for edge in (85, 84, 70, 69, 55, 54):
            self.assertIn(edge, seen)


class Runs(unittest.TestCase):
    M = [(60., .05, 1.), (104., .05, .45)]

    def test_unequal_repeat_counts_use_the_complete_pairs_and_say_so(self):
        r = belts.combine([(F, curve(self.M)), (F, curve(self.M)), (F, curve(self.M))],
                          [(F, curve(self.M)), (F, curve(self.M))], fmin=5., fmax=135.)
        self.assertEqual(r["repeats"], 2)
        self.assertEqual(r["rating"]["score"], 100)
        self.assertIn("run 3 of belt A had no partner run", r["left_out"])
        self.assertEqual(r["notes"][0], r["left_out"])
        r = belts.combine([(F, curve(self.M))],
                          [(F, curve(self.M)), (F, curve(self.M))], fmin=5., fmax=135.)
        self.assertIn("run 2 of belt B", r["left_out"])
        r = belts.combine([(F, curve(self.M))], [(F, curve(self.M))], fmin=5., fmax=135.)
        self.assertNotIn("left_out", r)

    def test_a_flat_single_run_is_not_rated(self):
        for flat in (np.zeros(len(F)), np.full(len(F), 3.), np.full(len(F), np.nan)):
            r = belts.combine([(F, flat)], [(F, curve(self.M))], fmin=5., fmax=135.)
            self.assertIs(r["rated"], False)
            self.assertEqual(r["rating"]["verdict"], belts.NO_SIGNAL)
            self.assertIsNone(r["rating"]["score"])
            self.assertEqual(r["rating"]["text"], belts.FLAT_TEXT % (1, "A"))
        two = belts.combine([(F, curve(self.M)), (F, np.zeros(len(F)))],
                            [(F, curve(self.M)), (F, curve(self.M))], fmin=5., fmax=135.)
        self.assertEqual(two["rating"]["text"], belts.FLAT_TEXT % (2, "A"))
        self.assertIs(two["rated"], False)

    def test_noise_without_a_resonance_is_not_rated(self):
        # two curves of noise only: no peak on either belt. Nothing to
        # compare, so no number (it used to come out near 50)
        for seed in range(6):
            rng = np.random.RandomState(seed)
            a = 1e-3 * (1. + .3 * rng.rand(len(F)))
            b = 1e-3 * (1. + .3 * rng.rand(len(F)))
            r = belts.combine([(F, a)], [(F, b)], fmin=5., fmax=135.)
            self.assertEqual(r["rating"]["verdict"], belts.NO_SIGNAL, seed)
            self.assertIsNone(r["rating"]["score"])
            self.assertIs(r["rated"], False)
            self.assertEqual(r["rating"]["text"], belts.NO_PEAK_TEXT)
        # one belt with a resonance and one without is a real result
        r = belts.combine([(F, curve(self.M))],
                          [(F, np.full(len(F), 1e-3) * (1. + F / 1e4))],
                          fmin=5., fmax=135.)
        self.assertIsNotNone(r["rating"]["score"])

    def test_losing_sight_of_a_peak_never_makes_a_fault_cheaper(self):
        # a second resonance on belt B moves away from belt A's and widens
        # until the peak finder no longer sees it: the rating only falls
        for z in (.03, .06, .1, .15, .2, .3):
            low, last = 101, 101
            for gap in np.arange(0., 16.01, .25):
                s = score([(50., .05, 1.), (90., z, .5)],
                          [(50., .05, 1.), (90. + gap, z, .5)])
                self.assertLessEqual(s, low + 2, (z, gap))
                self.assertLessEqual(abs(s - last) if last < 101 else 0, 6,
                                     (z, gap))
                last, low = s, min(low, s)
        # the same for a peak that sinks into its neighbour's flank
        low = 101
        for h in np.arange(0., 1.001, .02):
            s = score([(50., .05, 1.)], [(50., .05, 1.), (80., .05, h)])
            self.assertLessEqual(s, low + 2, h)
            low = min(low, s)

    def test_the_result_lists_the_peaks_the_rating_went_by(self):
        import json
        from motioncal import report_sections, runs as runs_
        r = rate(peaks([(60., 1.), (100., .6)]), peaks([(63., 1.), (100., .6)]))
        rt = r["rating"]
        self.assertEqual([q["short"] for q in rt["pairs"]], ["1", "2"])
        self.assertEqual(rt["pairs"][0]["label"], "peak pair 1")
        self.assertIn("peak pair 1", rt["text"])
        self.assertIs(rt["pairs"][0]["costs"], True)
        self.assertAlmostEqual(rt["pairs"][0]["gap_hz"], 3., delta=.3)
        self.assertEqual(rt["lone"], [])
        self.assertEqual([m["text"] for m in rt["marks"]], ["1", "2"])
        # a peak on one belt only: in "lone" and in the marks, as worded
        r2 = rate(peaks([(60., 1.)]), peaks([(60., 1.), (95., .8)]))
        l2 = r2["rating"]["lone"]
        self.assertEqual([(x["belt"], round(x["hz"])) for x in l2], [("B", 95)])
        self.assertIn("95 Hz", r2["rating"]["text"])
        self.assertIn("B only", [m["text"] for m in r2["rating"]["marks"]])
        # the same from the stored curves, and it survives the run file
        st = json.loads(json.dumps(runs_.clean(r), default=runs_._json_default))
        self.assertEqual(st["rating"]["pairs"], rt["pairs"])
        st.pop("rating")
        again = belts.stored_rating(st)
        self.assertEqual([q["short"] for q in again["pairs"]], ["1", "2"])
        # the report's table is the rating's list
        html = report_sections.sec_belts({"belts": {"adxl345": r2}})
        self.assertIn("on belt B only", html)
        self.assertIn("the peaks the rating goes by", html)

    def test_borderline_goes_by_the_runs_own_ratings(self):
        a = [(F, curve(self.M)), (F, curve(self.M))]
        b = [(F, curve(self.M)), (F, curve([(62.2, .05, 1.), (104., .05, .45)]))]
        r = belts.combine(a, b, fmin=5., fmax=135.)
        if r["rated"]:
            per = [x["score"] for x in r["repeat_scores"]]
            self.assertEqual(r["borderline"], max(per) - min(per) > belts.SPREAD_POINTS)
            for x in r["repeat_scores"]:
                self.assertIn("rating_verdict", x)

    def test_a_sensor_without_signal_is_not_called_runs_disagree(self):
        good = belts.combine([(F, curve(self.M))] * 2, [(F, curve(self.M))] * 2,
                             fmin=5., fmax=135.)
        dead = belts.combine([(F, np.zeros(len(F)))] * 2, [(F, curve(self.M))] * 2,
                             fmin=5., fmax=135.)
        s = belts.sensors({"adxl345": good, "beacon": dead})
        self.assertIn("beacon gave no usable signal", s["note"])
        self.assertNotIn("disagree", s["note"])
        self.assertEqual(s["no_signal"], ["beacon"])
        s = belts.sensors({"adxl345": dead, "beacon": dead})
        self.assertNotIn("disagree", s["note"])


class StoredRuns(unittest.TestCase):
    def test_the_sentence_of_a_stored_rating_is_the_plain_one(self):
        from motioncal import runs
        r = rate([(60., .05, 1.), (104., .05, .45)], [(63., .05, 1.), (104., .05, .45)])
        fresh = r["rating"]
        old = __import__("json").loads(__import__("json").dumps(
            runs.clean(r), default=runs._json_default))
        old.pop("rating")
        for p in old["pairs"]:
            p.pop("a_fine_hz"), p.pop("b_fine_hz")
        rt = belts.stored_rating(old)
        self.assertTrue(rt["from_stored"])
        self.assertEqual(rt["version"], 2)
        for word in ("stored", "earlier version", "finer peak reading"):
            self.assertNotIn(word, rt["text"])
        self.assertLessEqual(abs(rt["score"] - fresh["score"]), 3)
        self.assertIsInstance(rt["score"], int)


class WiderSweeps(unittest.TestCase):
    """The same properties on other shapes: two and three resonances, the
    second peak small or tall, the gap in either pair, both directions."""

    def test_gap_in_either_pair_with_any_second_peak(self):
        for h2 in (.2, .45, .7, 1., 1.6):
            for which in (0, 1):
                for flip in (False, True):
                    last = 101
                    for gap in np.arange(0., 9.01, 0.05):
                        g = [gap, 0.] if which == 0 else [0., gap]
                        ma = peaks([(50., 1.), (95., h2)])
                        mb = peaks([(50. + g[0], 1.), (95. + g[1], h2)])
                        s = score(mb, ma) if flip else score(ma, mb)
                        self.assertLessEqual(s, last, (h2, which, flip, gap))
                        self.assertLessEqual(last - s, 3, (h2, which, flip, gap))
                        last = s

    def test_level_of_one_pair_only(self):
        for flip in (False, True):
            last = 101
            for q in 1.01 ** np.arange(0, 340):
                ma = peaks([(50., 1.), (95., .7)])
                mb = peaks([(50., q), (95., .7)])
                s = score(mb, ma) if flip else score(ma, mb)
                self.assertLessEqual(s, last, (flip, q))
                self.assertLessEqual(last - s, 2, (flip, q))
                last = s
            self.assertLess(last, 55)

    def test_second_peak_height_moves_the_rating_smoothly(self):
        for gap in (3., 5., 8.):
            last = None
            for h2 in np.arange(0.02, 2.5, 0.005):
                s = score(peaks([(50., 1.), (95., h2)]),
                          peaks([(50., 1.), (95. + gap, h2)]))
                if last is not None:
                    self.assertLessEqual(abs(s - last), 2, (gap, h2))
                last = s


if __name__ == "__main__":
    unittest.main()
