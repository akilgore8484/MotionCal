"""Belt scoring, the repeat check and the sensor comparison, on spectra of
real recordings.

The rating is Wobblescope's rule, as it has been since 0.22.0. Since 0.41.0
the score without the level difference is shown beside it (`without_level`),
and each paired peak is also read between the spectrum's points; neither
changes the rating. TheSameRatingAs0403 holds this version to the numbers
0.40.3 gives, to the last bit. TheStartingCases checks the second figure on
two-belt test signals made here, with the spectrum of the installed firmware
as `runs.analyze_belts` takes it.

tests/data/belt_spectra.npz holds the summed X+Y+Z spectra (Klipper's method)
of fifteen belt tests recorded on two printers on 18-20 December 2026, some
by Wobblescope and some by MotionCal. Wobblescope's recordings are cut to
each sweep's time window, as Wobblescope does. tests/data/belt_expected.json
holds the figures Wobblescope's rules give for each (worked out step by step
from the description of its method). Two were also read off Wobblescope's
own screen: 05:49 (96.1 % similarity, belt A 2.6x at 105-135 Hz,
Acceptable) and 17:07 (97.2 %, belt B 1.1x at 65-95 Hz, Good; peak pairs
1.5 / 0.0 / 0.0 Hz apart, 17.2 / 6.6 / 2.5 % amplitude difference).
"""
import json, os, tempfile, unittest
import numpy as np
from motioncal import report, runs, webapi
from motioncal.analysis import belts

HERE = os.path.dirname(os.path.abspath(__file__))
Z = np.load(os.path.join(HERE, "data", "belt_spectra.npz"))
EXPECTED = json.load(open(os.path.join(HERE, "data", "belt_expected.json")))


# What 0.40.3's own belts.py gives for the same fifteen recordings, and for the
# two pairs of repeat runs that are rated from their mean (written by that
# version's code on 23 December 2026)
SCORES_0403 = json.load(open(os.path.join(HERE, "data", "belt_scores_0403.json")))


def run_of(key, belt):
    return Z["%s__f%s" % (key, belt)], Z["%s__p%s" % (key, belt)]


def compare(key):
    return belts.compare(Z[key + "__fa"], Z[key + "__pa"], Z[key + "__pb"],
                         fmin=5., fmax=135., freqs_b=Z[key + "__fb"])


def combine(*keys):
    return belts.combine([run_of(k, "a") for k in keys],
                         [run_of(k, "b") for k in keys], 5., 135.)


class WobblescopeRules(unittest.TestCase):
    def test_every_recording_scores_as_wobblescope_would(self):
        self.assertEqual(len(EXPECTED), 15)
        for key, e in EXPECTED.items():
            with self.subTest(key):
                r = compare(key)
                self.assertAlmostEqual(100 * r["similarity"], e["similarity"],
                                       places=2)
                self.assertAlmostEqual(r["health"], e["score"], places=2)
                self.assertEqual(r["verdict"], e["verdict"])
                self.assertEqual([[round(p["a_hz"], 1), round(p["b_hz"], 1)]
                                  for p in r["pairs"]], e["pairs"])
                self.assertEqual([round(p[0], 1) for p in r["unpaired_a"]],
                                 e["unpaired_a"])
                self.assertEqual([round(p[0], 1) for p in r["unpaired_b"]],
                                 e["unpaired_b"])
                lev = r["level"]
                self.assertEqual(lev["state"], e["level"]["state"])
                self.assertAlmostEqual(lev["figure"], e["level"]["figure"],
                                       places=3)
                if lev["state"] == "found":
                    self.assertEqual(lev["stronger"], e["level"]["stronger"])
                    self.assertEqual((lev["from_hz"], lev["to_hz"]),
                                     (e["level"]["from_hz"], e["level"]["to_hz"]))

    def test_the_screen_readings(self):
        # what Wobblescope itself showed for these two recordings
        r = compare("seckit_ws_0549_beacon")
        self.assertAlmostEqual(100 * r["similarity"], 96.1, delta=0.05)
        self.assertEqual(r["verdict"], "Acceptable")
        lev = r["level"]
        self.assertEqual((lev["stronger"], lev["from_hz"], lev["to_hz"]),
                         ("A", 105., 135.))
        self.assertAlmostEqual(lev["ratio"], 2.6, delta=0.05)
        r = compare("seckit_ws_1707_adxl")
        self.assertAlmostEqual(100 * r["similarity"], 97.2, delta=0.05)
        self.assertEqual(r["verdict"], "Good")
        lev = r["level"]
        self.assertEqual((lev["stronger"], lev["from_hz"], lev["to_hz"]),
                         ("B", 65., 95.))
        self.assertAlmostEqual(lev["ratio"], 1.1, delta=0.05)
        self.assertEqual([round(abs(p["diff_hz"]), 1) for p in r["pairs"]],
                         [1.5, 0.0, 0.0])
        self.assertEqual([round(abs(p["height_diff_pct"]), 1)
                          for p in r["pairs"]], [17.2, 6.6, 2.5])

    def test_sweep_mode_runs_of_both_tools_agree(self):
        # 20 Dec, same point, Sweep mode: Wobblescope 17:07, MotionCal 20:44
        ws, mc = compare("seckit_ws_1707_adxl"), compare("seckit_mc_2044_adxl")
        self.assertEqual(ws["verdict"], mc["verdict"])
        self.assertLess(abs(ws["health"] - mc["health"]), 2.)
        self.assertLess(abs(ws["similarity"] - mc["similarity"]), 0.015)
        self.assertEqual([round(p["b_hz"]) for p in ws["pairs"]],
                         [round(p["b_hz"]) for p in mc["pairs"]])

    def test_peak_at_the_edge_of_the_sweep_is_found(self):
        # 0.21.3 looked for peaks inside the sweep only and missed the pair
        # near 130 Hz, which turned "Potential issue" into "Acceptable"
        r = compare("seckit_mc_0017_beacon")
        self.assertEqual(len(r["pairs"]), 3)
        self.assertGreater(r["pairs"][-1]["a_hz"], 128.)
        self.assertEqual(r["verdict"], "Potential issue")
        self.assertAlmostEqual(r["arithmetic"]["pair_factor"], 2. / 3.)

    def test_level_windows_start_at_the_sweep_start(self):
        r = compare("mercury_mc_1907_beacon")
        self.assertEqual(r["level"]["from_hz"] % 10., 5.)   # 5, 15, 25 ...
        self.assertEqual(r["verdict"], "Good")              # 0.21.3: Excellent

    def test_arithmetic_adds_up(self):
        for key in EXPECTED:
            a = compare(key)["arithmetic"]
            raw = (a["similarity_pct"] * a["level_factor"] * a["pair_factor"]
                   - sum(u["points"] for u in a["unpaired"]))
            self.assertAlmostEqual(max(0., min(100., raw)), a["result"], places=6)
            self.assertEqual(a["level_factor"], min(
                1., compare(key)["level"]["figure"] / belts.TOLERANCE))
        text = belts.arithmetic_text(compare("seckit_mc_0017_beacon"))
        self.assertIn("2/3 (3 peak pairs)", text)
        self.assertTrue(text.endswith("= 43"))
        self.assertIn("lone peak, belt B, 110 Hz",
                      belts.arithmetic_text(compare("seckit_ws_0633_beacon")))

    def test_dead_curve_is_a_failed_test(self):
        f, p = run_of("seckit_ws_0549_beacon", "a")
        r = belts.compare(f, p, np.zeros(len(p)), fmin=5., fmax=135.)
        self.assertEqual((r["health"], r["verdict"]),
                         (0, "Mechanical issue detected"))

    def test_json_safe(self):
        json.dumps(runs.clean(compare("seckit_ws_0633_beacon")))
        json.dumps(runs.clean(combine("seckit_ws_0715_beacon",
                                      "seckit_ws_0722_beacon")))


class TheSameRatingAs0403(unittest.TestCase):
    """The rating did not change with 0.41.0: not by a rounding."""

    def test_every_recording(self):
        self.assertEqual(sorted(SCORES_0403["single"]), sorted(EXPECTED))
        for key, (health, verdict, how) in SCORES_0403["single"].items():
            with self.subTest(key):
                r = compare(key)
                self.assertAlmostEqual(r["health"], health, places=9)
                self.assertEqual(r["verdict"], verdict)
                self.assertEqual(belts.arithmetic_text(r), how)
                self.assertEqual(r["scoring"], SCORES_0403["scoring"])

    def test_repeat_runs(self):
        for keys, (health, verdict, how, each) in SCORES_0403["repeats"].items():
            with self.subTest(keys):
                r = combine(*keys.split(" "))
                self.assertAlmostEqual(r["health"], health, places=9)
                self.assertEqual(r["verdict"], verdict)
                self.assertEqual(belts.arithmetic_text(r), how)
                self.assertEqual([x["arithmetic"] for x in r["repeat_scores"]],
                                 each)

    def test_the_identifier_is_the_one_0403_wrote(self):
        self.assertEqual(belts.SCORING, "wobblescope-2")


class WithoutTheLevelDifference(unittest.TestCase):
    """0.41.0: a second figure beside the rating, the level factor left out."""

    def test_it_is_the_same_arithmetic_with_a_factor_of_one(self):
        shown = 0
        for key in EXPECTED:
            with self.subTest(key):
                r = compare(key)
                a, w = r["arithmetic"], r.get("without_level")
                if a["level_factor"] == 1.:
                    self.assertIsNone(w)
                    continue
                shown += 1
                raw = (a["similarity_pct"] * a["pair_factor"]
                       - sum(u["points"] for u in a["unpaired"]))
                self.assertAlmostEqual(w["health"], raw, places=9)
                self.assertGreater(w["health"], r["health"])
                self.assertEqual(w["verdict"], belts.verdict_for(w["health"]))
                self.assertTrue(w["text"].startswith(
                    "Without the level difference: %.0f (%s). " % (
                        w["health"], w["verdict"])))
                self.assertIn("the old compatibility score is %.0f (%s)" % (
                    r["health"], r["verdict"]), w["text"])
                self.assertIn("for comparison only", w["text"])
                self.assertIn("not a tension reading", w["text"])
        self.assertGreater(shown, 5)
        self.assertLess(shown, 15)      # and some have no level difference

    def test_no_line_when_it_would_repeat_the_rating(self):
        self.assertIsNone(belts.without_level_text(83.4, 82.6))
        self.assertIn("84 (Excellent)", belts.without_level_text(83.6, 83.4))
        # the same whole number on two sides of a band's edge is a difference
        self.assertIn("70 (Excellent). This is for comparison only; the "
                      "old compatibility score is 70 (Good)",
                      belts.without_level_text(70.2, 69.8))

    def test_none_when_both_scores_are_0(self):
        # tall peaks without a partner take everything off, with or without
        # the level factor
        f = np.arange(0., 200.01, 1.5625)
        hump = lambda *at: sum(np.exp(-((f - c) / 5.) ** 2) for c in at) + 1e-3
        r = belts.compare(f, 3. * hump(25., 75., 120.), hump(50., 100.),
                          fmin=5., fmax=135.)
        self.assertEqual(r["health"], 0.)
        self.assertLess(r["arithmetic"]["level_factor"], 1.)
        self.assertIn("The score is 0 with or without it", r["level"]["text"])
        self.assertNotIn("This lowers the score", r["level"]["text"])
        self.assertNotIn("without_level", r)

    def test_runs_that_disagree_have_no_second_figure(self):
        r = combine("seckit_ws_0549_beacon", "seckit_ws_0633_beacon")
        self.assertIsNone(r["health"])
        self.assertIn("without_level", compare("seckit_ws_0549_beacon"))
        self.assertNotIn("without_level", r)


class LevelSentence(unittest.TestCase):
    def test_in_every_state(self):
        self.assertIsNone(belts.level_text({"state": "unavailable"}))
        self.assertIsNone(belts.level_text(None))
        self.assertIn("match in level", belts.level_text(
            {"state": "none", "figure": 1.}))
        text = compare("seckit_mc_2044_adxl")["level"]["text"]     # 1.10x
        self.assertIn("match in level", text)
        self.assertIn("1.10x", text)
        self.assertIn("up to 1.25x counts as matched", text)
        self.assertNotIn("lowers the score", text)
        text = compare("mercury_mc_1907_beacon")["level"]["text"]
        self.assertIn("This lowers the score. The two belts also differ in "
                      "frequency (the peak at 126 Hz shows on belt B only)",
                      text)
        for key in EXPECTED:
            text = compare(key)["level"]["text"]
            self.assertNotIn("None", text)
            self.assertNotIn("nan", text)

    def test_line_up_is_said_only_where_it_is_true_read_finer(self):
        text = compare("mercury_mc_1907_adxl")["level"]["text"]
        self.assertIn("peaks line up in frequency (no pair is more than "
                      "0.1 Hz apart, read between the points of the "
                      "spectrum", text)
        self.assertIn("up to 1 Hz apart counts as lined up", text)
        text = compare("seckit_ws_0549_beacon")["level"]["text"]
        self.assertNotIn("line up", text)
        self.assertIn("peak pair 2 is 1.6 Hz apart", text)
        lev = {"state": "found", "figure": .5, "stronger": "A", "ratio": 2.,
               "from_hz": 55., "to_hz": 85.}
        pair = lambda d: [{"label": "1", "a_fine_hz": 60., "b_fine_hz": 60. + d}]
        lone = {"belt": "B", "hz": 126., "points": 3.}
        for d in (0., 0.9, -1.):
            self.assertIn("line up", belts.level_text(lev, pair(d), []))
            self.assertNotIn("line up", belts.level_text(lev, pair(d), [lone]))
        for d in (1.1, -4.):
            self.assertNotIn("line up", belts.level_text(lev, pair(d), []))
        self.assertIn("peak pair 1 is 4.0 Hz apart, and 2 peaks show on one "
                      "belt only", belts.level_text(lev, pair(-4.), [lone] * 2))
        for key in EXPECTED:
            r = compare(key)
            far = max(abs(p["b_fine_hz"] - p["a_fine_hz"]) for p in r["pairs"])
            if "line up" in r["level"]["text"]:
                self.assertLessEqual(far, belts.LINED_UP_HZ)
                self.assertEqual(r["arithmetic"]["unpaired"], [])

    def test_no_peaks_at_all_is_not_called_peaks_that_line_up(self):
        # two curves that only rise: the sweep stops below the resonance
        f = np.arange(0., 200.01, 1.5625)
        a = 1e3 + f ** 3
        r = belts.compare(f, a, 2. * a, fmin=5., fmax=60.)
        self.assertEqual((r["pairs"], r["unpaired_a"], r["unpaired_b"]),
                         ([], [], []))
        self.assertEqual(r["level"]["state"], "found")
        self.assertIn("No peaks were found to compare in frequency",
                      r["level"]["text"])
        self.assertNotIn("line up", r["level"]["text"])

    def test_the_finer_reading_of_a_peak(self):
        # a peak of known shape sampled every 1.5 Hz, at every placement
        f = np.arange(0., 200., 1.5)
        worst = 0.
        for f0 in np.arange(60., 61.6, 0.1):
            p = 1. / ((1. - (f / f0) ** 2) ** 2 + (2 * .06 * f / f0) ** 2)
            top = f0 * np.sqrt(1. - 2. * .06 ** 2)      # where this curve peaks
            at = float(f[int(np.argmax(p))])
            worst = max(worst, abs(belts._fine(f, p, at) - top))
            self.assertLessEqual(abs(belts._fine(f, p, at) - at), 0.75)
        self.assertLess(worst, 0.12)        # the points alone: up to 0.75
        # not the highest of its three points, or at the edge: the point
        p = np.array([1., 2., 3., 4., 5.])
        f = np.arange(5.) * 1.5
        self.assertEqual(belts._fine(f, p, 3.), 3.)
        self.assertEqual(belts._fine(f, p, 6.), 6.)
        self.assertEqual(belts._fine(f, np.zeros(5), 3.), 3.)
        # what is listed and paired stays on the measured points
        r = compare("seckit_ws_0549_beacon")
        self.assertEqual([round(x["diff_hz"], 1) for x in r["pairs"]],
                         [-0.0, 3.2])
        self.assertEqual([round(abs(x["b_fine_hz"] - x["a_fine_hz"]), 1)
                          for x in r["pairs"]], [0.1, 1.6])
        for x in r["pairs"]:
            self.assertLessEqual(abs(x["a_fine_hz"] - x["a_hz"]), 0.81)
            self.assertLessEqual(abs(x["b_fine_hz"] - x["b_hz"]), 0.81)

    def test_the_console_clause_and_stored_results(self):
        r = compare("mercury_mc_1907_beacon")
        self.assertNotIn("level", " ".join(r["notes"]))
        self.assertIn("the belt B sweep responds with a median of 1.9x the "
                      "power of belt A from 105 to 135 Hz", belts.level_note(r))
        self.assertIsNone(belts.level_note(compare("seckit_mc_2044_adxl")))
        # stored by 0.40.3: the sentence is among its notes already
        r["level"].pop("text")
        self.assertIsNone(belts.level_note(r))

    def test_a_result_stored_by_0_40_3_still_reads(self):
        old = {"arithmetic": {"similarity_pct": 92.8, "level_factor": 0.70,
                              "pairs": 3, "pair_factor": 2. / 3.,
                              "unpaired": [], "result": 43.0}}
        self.assertEqual(belts.arithmetic_text(old), "92.8 % similarity x 0.70 "
                         "(level difference) x 2/3 (3 peak pairs) = 43")


class Repeats(unittest.TestCase):
    """Two back-to-back runs with nothing changed between them."""

    def test_runs_that_disagree_get_no_rating(self):
        # 20 Dec 07:15 and 07:22: belt B's response jumped between them;
        # scored one by one they give 96 and 0
        r = combine("seckit_ws_0715_beacon", "seckit_ws_0722_beacon")
        self.assertEqual(r["verdict"], belts.UNSTABLE)
        self.assertIsNone(r["health"])
        self.assertFalse(r["rated"])
        self.assertEqual([round(x["health"]) for x in r["repeat_scores"]],
                         [96, 0])
        st = r["stability"]
        self.assertTrue(st["a"]["stable"])
        self.assertFalse(st["b"]["stable"])
        self.assertLess(st["b"]["r"], 0.90)
        d = st["b"]["differs"]
        self.assertEqual(d["stronger_run"], 2)
        self.assertGreaterEqual(d["from_hz"], 95.)
        self.assertGreater(d["ratio"], 2.)
        self.assertIn("belt B disagree", r["notes"][0])
        self.assertNotIn("belt A disagree", " ".join(r["notes"]))
        self.assertIn("run by run this test rated", r["notes"][-1])
        self.assertEqual(len(r["runs"]["b"]), 2)
        self.assertEqual(len(r["runs"]["b"][0]), len(r["freqs"]))
        self.assertEqual(belts.arithmetic_text(r), "")

    def test_the_same_jump_across_the_earlier_pair(self):
        r = combine("seckit_ws_0549_beacon", "seckit_ws_0633_beacon")
        self.assertIsNone(r["health"])
        self.assertFalse(r["stability"]["b"]["stable"])

    def test_runs_that_agree_are_rated_from_their_mean(self):
        for chip, score in (("beacon", 97), ("adxl", 74)):
            r = combine("seckit_ws_0732_" + chip, "seckit_ws_0738_" + chip)
            self.assertTrue(r["rated"])
            self.assertEqual(r["verdict"], "Excellent")
            self.assertAlmostEqual(r["health"], score, delta=1.)
            self.assertGreater(r["stability"]["a"]["r"], 0.99)
            self.assertGreater(r["stability"]["b"]["r"], 0.99)
            self.assertFalse(r["borderline"])
            self.assertEqual(r["repeats"], 2)

    def test_same_state_runs_agree_and_cross_state_runs_do_not(self):
        calm = ["seckit_ws_0549_beacon", "seckit_ws_0715_beacon",
                "seckit_ws_0732_beacon", "seckit_ws_0738_beacon"]
        jumped = ["seckit_ws_0633_beacon", "seckit_ws_0722_beacon"]
        rep = lambda x, y: belts.repeatability(
            [run_of(x, "b"), run_of(y, "b")], 5., 135.)["r"]
        for i, x in enumerate(calm):
            for y in calm[i + 1:]:
                self.assertGreater(rep(x, y), belts.STABLE_R + 0.03)
        self.assertGreater(rep(*jumped), belts.STABLE_R + 0.03)
        for x in calm:
            for y in jumped:
                self.assertLess(rep(x, y), belts.STABLE_R - 0.05)
        # belt A never jumped: all six runs agree
        for i, x in enumerate(calm + jumped):
            for y in (calm + jumped)[i + 1:]:
                self.assertGreater(belts.repeatability(
                    [run_of(x, "a"), run_of(y, "a")], 5., 135.)["r"],
                    belts.STABLE_R + 0.03)

    def test_one_run_is_the_plain_comparison(self):
        r = combine("seckit_ws_0549_beacon")
        self.assertEqual(r["repeats"], 1)
        self.assertNotIn("stability", r)
        self.assertAlmostEqual(r["health"], compare("seckit_ws_0549_beacon")[
            "health"], places=6)
        self.assertAlmostEqual(r["health"],
                               EXPECTED["seckit_ws_0549_beacon"]["score"],
                               places=2)

    def test_three_runs_use_the_weakest_pair(self):
        r = combine("seckit_ws_0732_beacon", "seckit_ws_0738_beacon",
                    "seckit_ws_0722_beacon")
        self.assertIsNone(r["health"])
        self.assertEqual(len(r["repeat_scores"]), 3)


def unrated(r):
    """A result as stored before 0.44.0: no rating, the old score decides."""
    r.pop("rating", None)
    return r


class Sensors(unittest.TestCase):
    def test_with_ratings_the_sensors_are_compared_by_them(self):
        s = belts.sensors({
            "adxl345": combine("seckit_ws_0732_adxl", "seckit_ws_0738_adxl"),
            "beacon": combine("seckit_ws_0732_beacon", "seckit_ws_0738_beacon")})
        for x in s["rows"]:
            self.assertEqual(x["v"], x["rating_verdict"])
            self.assertEqual(x["h"], x["score"])
        self.assertAlmostEqual(s["spread"], abs(s["rows"][0]["score"]
                                                - s["rows"][1]["score"]))

    def test_two_sensors_same_band(self):
        s = belts.sensors({
            "adxl345": unrated(combine("seckit_ws_0732_adxl", "seckit_ws_0738_adxl")),
            "beacon": unrated(combine("seckit_ws_0732_beacon", "seckit_ws_0738_beacon"))})
        self.assertTrue(s["agree"])
        self.assertAlmostEqual(s["spread"], 23., delta=1.5)
        self.assertEqual([x["chip"] for x in s["rows"]], ["adxl345", "beacon"])

    def test_two_sensors_different_bands(self):
        s = belts.sensors({"adxl345": unrated(compare("seckit_mc_0017_adxl")),
                           "beacon": unrated(compare("seckit_mc_0017_beacon"))})
        self.assertFalse(s["agree"])
        self.assertIn("adxl345 says Acceptable", s["note"])
        self.assertIn("beacon says Potential issue", s["note"])
        self.assertIn("borderline", s["note"])

    def test_only_one_sensor_sees_the_runs_disagree(self):
        s = belts.sensors({
            "adxl345": combine("seckit_ws_0732_adxl", "seckit_ws_0738_adxl"),
            "beacon": combine("seckit_ws_0715_beacon", "seckit_ws_0722_beacon")})
        self.assertFalse(s["agree"])
        self.assertIn("mount", s["note"])
        self.assertIsNone(s["rows"][1]["health"])

    def test_sensors_analysed_from_different_sweeps(self):
        # a sweep was recorded twice (samples lost) and the sensors did not
        # keep the same recording: a difference between them need not come
        # from the sensors (runs._note_different_sweeps sets the field)
        pair = {"adxl345": unrated(compare("seckit_mc_0017_adxl")),
                "beacon": unrated(compare("seckit_mc_0017_beacon"))}
        same = belts.sensors(pair)
        self.assertNotIn("different_sweeps", same)
        self.assertIn("for the same motion", same["note"])
        for r in pair.values():
            r["different_sweeps"] = True
        s = belts.sensors(pair)
        self.assertTrue(s["different_sweeps"])
        self.assertFalse(s["agree"])
        self.assertNotIn("same motion", s["note"])
        self.assertIn("not for the same sweeps: a sweep was recorded twice "
                      "because samples were lost", s["note"])
        self.assertIn("adxl345 says Acceptable, beacon says Potential issue",
                      s["note"])
        # one sensor's runs disagree: not laid at its mount
        s = belts.sensors({
            "adxl345": dict(combine("seckit_ws_0732_adxl",
                                    "seckit_ws_0738_adxl"),
                            different_sweeps=True),
            "beacon": dict(combine("seckit_ws_0715_beacon",
                                   "seckit_ws_0722_beacon"),
                           different_sweeps=True)})
        self.assertFalse(s["agree"])
        self.assertIn("does not show that the sensor's mount is at fault",
                      s["note"])
        self.assertNotIn("look at its mount first", s["note"])

    def test_every_sensor_sees_it(self):
        u = combine("seckit_ws_0715_beacon", "seckit_ws_0722_beacon")
        s = belts.sensors({"a": u, "b": u})
        self.assertIsNone(s["agree"])
        self.assertIn("machine itself", s["note"])

    def test_one_sensor_is_no_comparison(self):
        self.assertIsNone(belts.sensors({"beacon": compare("seckit_ws_0549_beacon")}))


def write_run(d, plan, chips=("chip",)):
    """A run folder with belt recordings. plan: {(axis, repeat): extra tone
    amplitude at 110 Hz}."""
    os.makedirs(os.path.join(d, runs.RAW))
    rate, n = 3200., 96000
    t = np.arange(n) / rate
    for chip in chips:
        rng = np.random.default_rng(7)
        for (axis, rep), extra in plan.items():
            x = (np.sin(2 * np.pi * 60 * t) + .6 * np.sin(2 * np.pi * 85 * t)
                 + extra * np.sin(2 * np.pi * 110 * t)
                 + .02 * rng.standard_normal(n))
            y = x if axis == "a" else -x
            xyz = np.stack([x, y, .02 * rng.standard_normal(n)], 1)
            name = "shaper_%s_%s%s.npz" % (axis, chip,
                                           "_r%d" % rep if rep > 1 else "")
            runs.save_npz(os.path.join(d, runs.RAW, name), {"t": t, "xyz": xyz},
                          {"chip": chip, "axis": axis, "repeat": rep,
                           "fmin": 5., "fmax": 135., "accel_per_hz": 75.,
                           "hz_per_sec": 1.})
    runs.write_json(os.path.join(d, "meta.json"),
                    {"run_id": os.path.basename(d), "tests": ["belts"],
                     "done": ["belts"], "warnings": [], "errors": []})


class RunFolder(unittest.TestCase):
    def test_repeat_recordings_are_read_as_runs(self):
        d = os.path.join(tempfile.mkdtemp(), "20261220-080000")
        write_run(d, {("b", 1): 0., ("a", 1): 0., ("b", 2): 0., ("a", 2): 0.},
                  chips=("one", "two"))
        res = runs.analyze_run(d)
        self.assertEqual(res["errors"], [])
        r = res["belts"]["one"]
        self.assertEqual(r["repeats"], 2)
        self.assertTrue(r["rated"])
        self.assertEqual(r["scoring"], "wobblescope-2")
        self.assertTrue(res["belts_sensors"]["agree"])
        html = open(os.path.join(d, "report.html")).read()
        self.assertIn("The sensors side by side", html)
        self.assertIn("mean of 2 runs of each belt", html)
        # 0.44.0: only the rating is shown; its terms are folded away
        self.assertNotIn("How the score comes about", html)
        self.assertNotIn("ld compatibility score", html)
        self.assertIn("<details><summary>How this rating is worked out", html)
        self.assertIn("Run against run", html)
        self.assertTrue(any("mean of 2 runs" in s for s in res["summary"]))

    def test_a_belt_that_changes_between_runs(self):
        d = os.path.join(tempfile.mkdtemp(), "20261220-080100")
        write_run(d, {("b", 1): 0., ("a", 1): 0., ("b", 2): 0., ("a", 2): 3.})
        res = runs.analyze_run(d)
        self.assertEqual(res["errors"], [])
        r = res["belts"]["chip"]
        self.assertEqual(r["verdict"], belts.UNSTABLE)
        self.assertIsNone(r["health"])
        self.assertFalse(r["stability"]["b"]["stable"])     # file a = belt B
        self.assertTrue(r["stability"]["a"]["stable"])
        d_ = r["stability"]["b"]["differs"]
        self.assertTrue(d_["from_hz"] <= 110. < d_["to_hz"])
        html = open(os.path.join(d, "report.html")).read()
        self.assertIn("Runs disagree", html)
        self.assertIn("no rating", html)
        self.assertIn("run 2", html)                # every run drawn
        self.assertNotIn("health 0 %", html)
        self.assertTrue(any(s.startswith("Belts (chip): Runs disagree")
                            for s in res["summary"]))
        self.assertIsNone(res["belts_sensors"])     # one sensor

    def test_single_runs_and_old_folders_still_work(self):
        d = os.path.join(tempfile.mkdtemp(), "20261220-080200")
        write_run(d, {("b", 1): 0., ("a", 1): 0.})
        r = runs.analyze_run(d)["belts"]["chip"]
        self.assertEqual(r["repeats"], 1)
        self.assertNotIn("stability", r)
        self.assertIsNotNone(r["health"])

    def test_before_run_without_a_rating(self):
        root = tempfile.mkdtemp()
        old, new = (os.path.join(root, n) for n in ("20261220-080000",
                                                    "20261220-090000"))
        write_run(old, {("b", 1): 0., ("a", 1): 0., ("b", 2): 0., ("a", 2): 3.})
        runs.analyze_run(old)
        write_run(new, {("b", 1): 0., ("a", 1): 0., ("b", 2): 0., ("a", 2): 0.})
        res = runs.analyze_run(new)
        self.assertEqual(res["errors"], [])
        html = open(os.path.join(new, "report.html")).read()
        self.assertIn("before (run 20261220-080000): Runs disagree", html)

    def test_a_before_run_scored_by_other_rules_is_a_warning(self):
        # review of 0.41.0: the report said so in grey text two lines below
        # "before: Potential issue"; a rating by other rules is not like
        # for like, and that is a warning
        root = tempfile.mkdtemp()
        old, new = (os.path.join(root, n) for n in ("20261220-080000",
                                                    "20261220-090000"))
        plan = {("b", 1): 0., ("a", 1): 0.}
        write_run(old, plan)
        runs.analyze_run(old)
        stored = json.load(open(os.path.join(old, "results.json")))
        stored["belts"]["chip"].pop("scoring")          # as before 0.22.0
        stored["belts"]["chip"].pop("rating")
        json.dump(stored, open(os.path.join(old, "results.json"), "w"))
        write_run(new, plan)
        res = runs.analyze_run(new)
        self.assertEqual(res["errors"], [])
        html = open(os.path.join(new, "report.html")).read()
        # 0.44.0: this run has a rating, the earlier one (curves made the
        # older way) has none: nothing is set beside the rating
        self.assertIn("run 20261220-080000 has no rating to compare with", html)
        self.assertNotIn("data-belt-rules", html)
        # the same rules on both sides: no such line
        write_run(os.path.join(root, "20261220-100000"), plan)
        runs.analyze_run(os.path.join(root, "20261220-100000"))
        html = open(os.path.join(root, "20261220-100000", "report.html")).read()
        self.assertNotIn("data-belt-rules", html)

    def test_a_before_run_scored_by_0403_is_like_for_like(self):
        # the rule and its identifier did not change with 0.41.0
        root = tempfile.mkdtemp()
        old, new = (os.path.join(root, n) for n in ("20261220-080000",
                                                    "20261220-090000"))
        plan = {("b", 1): 0., ("a", 1): 0.}
        write_run(old, plan)
        runs.analyze_run(old)
        stored = json.load(open(os.path.join(old, "results.json")))
        r = stored["belts"]["chip"]                     # as 0.40.3 left it
        r["scoring"] = SCORES_0403["scoring"]
        r["level"].pop("text")
        r.pop("without_level", None)
        json.dump(stored, open(os.path.join(old, "results.json"), "w"))
        write_run(new, plan)
        self.assertEqual(runs.analyze_run(new)["errors"], [])
        html = open(os.path.join(new, "report.html")).read()
        self.assertIn("before (run 20261220-080000)", html)
        self.assertNotIn("data-belt-rules", html)

    def test_the_report_shows_the_score_without_the_level_difference(self):
        from motioncal import report_sections
        r = compare("mercury_mc_1907_beacon")
        html = report_sections.sec_belts({"belts": {"chip": r}})
        self.assertNotIn("data-belt-without", html)     # not beside a rating
        self.assertNotIn("level difference)", html)
        r = unrated(r)                  # a result stored before 0.44.0
        html = report_sections.sec_belts({"belts": {"chip": r}})
        self.assertIn("<p class='muted' data-belt-without>Without the level "
                      "difference: 96 (Excellent). This is for comparison "
                      "only; the old compatibility score is 60 (Good).", html)
        self.assertIn("x 0.64 (level difference)", html)
        r = unrated(compare("seckit_mc_2044_adxl"))          # matched in level
        html = report_sections.sec_belts({"belts": {"chip": r}})
        self.assertNotIn("data-belt-without", html)
        # a result of a 0.41.0 development build (other rule, other fields)
        r = unrated(compare("mercury_mc_1907_beacon"))
        r.update(scoring="motioncal-4")
        r.pop("without_level")
        r["arithmetic"].update(level_factor=0.97, level_full=0.64,
                               level_weight=0.08, level_why="x")
        html = report_sections.sec_belts({"belts": {"chip": r}})
        self.assertIn("x 0.97 (level difference)", html)
        self.assertNotIn("data-belt-without", html)

    def test_the_report_shows_the_finer_distance_beside_the_points(self):
        d = os.path.join(tempfile.mkdtemp(), "20261220-080300")
        write_run(d, {("b", 1): 0., ("a", 1): 0.})
        r = runs.analyze_run(d)["belts"]["chip"]
        html = open(os.path.join(d, "report.html")).read()
        self.assertTrue(r["pairs"])
        # 0.44.0: the table lists the peaks the rating went by, read finer
        self.assertIn("Δ Hz (B - A)", html)
        self.assertIn("data-belt-finer", html)
        self.assertIn("the peaks the rating goes by", html)
        self.assertTrue(r["rating"]["pairs"])
        for p_ in r["rating"]["pairs"]:
            self.assertIn("%+.1f" % p_["gap_hz"], html)
        # a rating without that list (stored by an earlier 0.44.0 build):
        # the peak finder's table, with the finer distance beside the points
        from motioncal import report_sections
        r["rating"].pop("pairs")
        mid = report_sections.sec_belts({"belts": {"chip": r}})
        self.assertIn("Δ Hz read finer", mid)
        self.assertIn("The rating goes by the finer reading", mid)
        for p_ in r["pairs"]:
            self.assertIn("%+.1f" % (p_["b_fine_hz"] - p_["a_fine_hz"]), mid)
        # a result stored by 0.40.3 has no finer reading: five columns
        for p_ in r["pairs"]:
            for k in ("a_fine_hz", "b_fine_hz"):
                p_.pop(k)
        old = report_sections.sec_belts({"belts": {"chip": r}})
        self.assertNotIn("read finer", old)
        self.assertIn("height Δ (of highest)", old)


class Settings(unittest.TestCase):
    def test_belt_repeats_is_an_allowed_argument(self):
        for cmd in ("test_belts", "collect"):
            self.assertIn("BELT_REPEATS", webapi.COMMANDS[cmd][1])
        self.assertNotIn("BELT_REPEATS", webapi.COMMANDS["test_shaper"][1])
        self.assertEqual(webapi.DEFAULT_SETTINGS["belt_repeats"], "")


# -- two-belt test signals, spectrum by the installed firmware ----------------
KLIPPER = os.environ.get("KLIPPER", "/home/claude/ref/klipper")
HAVE_KLIPPER = os.path.exists(os.path.join(KLIPPER, "klippy", "extras",
                                           "shaper_calibrate.py"))
BELT_A, BELT_B = -1., 1.        # the diagonals: +X-Y and +X+Y
RATE = 3200.
_KFIT, _SPECTRA = [], {}


def belt_recording(modes, diagonal, power=1., seed=1, noise=150.):
    """t, xyz of one belt's sweep as the belt test records it: 5 to 135 Hz
    at 1 Hz/s, 60 mm/s^2 per Hz, along one diagonal, through resonances
    [(Hz, damping, gain)]. `power` scales the power of the response, not the
    sensor's noise. A tenth of the motion also shows across the diagonal and
    on Z, a little late, and Z carries gravity."""
    rng = np.random.default_rng(seed)
    n = int(130 * RATE)
    ts = np.arange(n) / RATE
    drive = 60. * (5. + ts) * np.sin(2 * np.pi * (5. * ts + 0.5 * ts * ts))
    f = np.fft.rfftfreq(n, 1 / RATE)
    h = np.zeros(len(f), complex)
    for f0, z, g in modes:
        h += g * f0 * f0 / (f0 * f0 - f * f + 2j * z * f0 * f)
    y = np.fft.irfft(np.fft.rfft(drive) * h, n) * np.sqrt(power)
    along = np.array([1., diagonal, 0.]) / np.sqrt(2)
    across = np.array([1., -diagonal, 0.]) / np.sqrt(2)
    xyz = (np.outer(y, along) + 0.1 * np.outer(np.roll(y, 5), across)
           + 0.1 * np.outer(np.roll(y, 9), [0., 0., 1.]))
    xyz[:, 2] += 9810.
    xyz += rng.normal(0., noise, xyz.shape)
    return 1000. + ts, xyz.astype(np.float32)


def firmware_spectrum(modes, diagonal, power=1.):
    """Frequencies and summed X+Y+Z spectrum of one belt's sweep, by the
    installed firmware's own code, the call `runs.analyze_belts` makes."""
    key = (tuple(tuple(m) for m in modes), diagonal, power)
    if key not in _SPECTRA:
        if not _KFIT:
            from motioncal.analysis import shaper_fit
            _KFIT.append(shaper_fit.KlipperFit(KLIPPER))
        t, xyz = belt_recording(modes, diagonal, power,
                                seed=11 if diagonal == BELT_A else 12)
        cd = _KFIT[0].psd(t, np.asarray(xyz, float))
        _SPECTRA[key] = (np.asarray(cd.freq_bins, float),
                         np.asarray(cd.psd_sum, float))
    return _SPECTRA[key]


def rated(modes_a, modes_b, power_a=1., power_b=1.):
    """The belt result of two sweeps, as `runs.analyze_belts` gets it."""
    return belts.combine([firmware_spectrum(modes_a, BELT_A, power_a)],
                         [firmware_spectrum(modes_b, BELT_B, power_b)],
                         fmin=5., fmax=135.)


def two_modes(main, second=104., gain=0.45):
    return [(main, 0.05, 1.), (second, 0.05, gain)]


@unittest.skipUnless(HAVE_KLIPPER, "Klipper not available")
class TheStartingCases(unittest.TestCase):
    """The cross-check that started this: one path at twice the power with
    every peak in place rates Good where identical belts rate Excellent."""

    def test_identical_belts(self):
        r = rated(two_modes(60.), two_modes(60.))
        self.assertGreater(r["health"], 99.5)
        self.assertEqual(r["verdict"], "Excellent")
        self.assertNotIn("without_level", r)
        self.assertIn("match in level", r["level"]["text"])
        self.assertEqual(r["notes"], [])

    def test_the_same_peaks_with_one_path_at_twice_the_power(self):
        for pa, pb, who in ((1., 2., "B"), (2., 1., "A")):
            r = rated(two_modes(60.), two_modes(60.), pa, pb)
            lev = r["level"]
            self.assertEqual((lev["state"], lev["stronger"]), ("found", who))
            self.assertAlmostEqual(lev["ratio"], 2., delta=0.1)
            self.assertAlmostEqual(r["health"], 62.5, delta=1.)
            self.assertEqual(r["verdict"], "Good")
            w = r["without_level"]
            self.assertAlmostEqual(w["health"], 100., delta=0.5)
            self.assertEqual(w["verdict"], "Excellent")
            self.assertIn("Without the level difference: 100 (Excellent). "
                          "This is for comparison only; the old compatibility score is %.0f "
                          "(Good)" % r["health"], w["text"])
            self.assertIn("This lowers the score. The two belts' peaks line "
                          "up in frequency", lev["text"])
            self.assertEqual(r["notes"], [])
            self.assertIn("x 0.6", belts.arithmetic_text(r))

    def test_a_6_hz_mismatch(self):
        r = rated(two_modes(60.), two_modes(66.), 1., 2.)
        self.assertEqual(r["verdict"], "Issue detected")
        self.assertAlmostEqual(r["health"], 6.5, delta=1.)
        self.assertNotIn("line up", r["level"]["text"])
        self.assertIn("peak pair 1 is 6.0 Hz apart", r["level"]["text"])
        self.assertTrue(any("check that both belts have the same tension" in n
                            for n in r["notes"]))
        # the two figures are far apart here, and the line shows both
        self.assertGreater(r["without_level"]["health"], 50.)

    def test_through_the_run_folder(self):
        # the same two sweeps as files: analyze_belts gives the same result
        d = os.path.join(tempfile.mkdtemp(), "20261223-120000")
        os.makedirs(os.path.join(d, runs.RAW))
        for axis, diagonal, power in (("b", BELT_A, 1.), ("a", BELT_B, 2.)):
            t, xyz = belt_recording(two_modes(60.), diagonal, power,
                                    seed=11 if diagonal == BELT_A else 12)
            runs.save_npz(os.path.join(d, runs.RAW, "shaper_%s_adxl345.npz"
                                       % axis), {"t": t, "xyz": xyz},
                          {"chip": "adxl345", "axis": axis, "repeat": 1,
                           "fmin": 5., "fmax": 135., "accel_per_hz": 60.,
                           "hz_per_sec": 1.})
        r = runs.analyze_belts(d, {"klipper_path": KLIPPER}, KLIPPER)["adxl345"]
        direct = rated(two_modes(60.), two_modes(60.), 1., 2.)
        self.assertEqual(r["spectrum"], "klipper")
        self.assertEqual(r["scoring"], "wobblescope-2")
        self.assertAlmostEqual(r["health"], direct["health"], places=6)
        self.assertEqual(r["without_level"]["text"],
                         direct["without_level"]["text"])
        line = [x for x in runs.summary_lines({}, {"belts": {"adxl345": r}})
                if x.startswith("Belts")]
        # 0.44.0: the rating and nothing of the old score; 0.44.1: and the
        # rating's own sum line, as on the page and in the report
        self.assertEqual(len(line), 2)
        self.assertTrue(line[0].startswith("Belts (adxl345): Excellent, rating "))
        self.assertNotIn("compatibility", line[0])
        self.assertEqual(line[1], "Belts (adxl345), how the rating is worked "
                         "out: %s" % r["rating"]["sum"])
        r.pop("rating")                 # a result stored without one: as before
        line = [x for x in runs.summary_lines({}, {"belts": {"adxl345": dict(
            r, freqs=None)}}) if x.startswith("Belts")]
        self.assertIn("Belts (adxl345): Good, similarity 100 %; the belt B "
                      "sweep responds with a median of 2.0x the power of "
                      "belt A", line[0])


if __name__ == "__main__":
    unittest.main()
