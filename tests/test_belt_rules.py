"""Belt scoring by Wobblescope's rules, the repeat check and the sensor
comparison, on spectra of real recordings.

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
        self.assertIn("96, 0", r["notes"][-1])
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

    def test_one_run_is_wobblescopes_comparison_as_it_is(self):
        r = combine("seckit_ws_0549_beacon")
        self.assertEqual(r["repeats"], 1)
        self.assertNotIn("stability", r)
        self.assertAlmostEqual(r["health"],
                               EXPECTED["seckit_ws_0549_beacon"]["score"],
                               places=2)

    def test_three_runs_use_the_weakest_pair(self):
        r = combine("seckit_ws_0732_beacon", "seckit_ws_0738_beacon",
                    "seckit_ws_0722_beacon")
        self.assertIsNone(r["health"])
        self.assertEqual(len(r["repeat_scores"]), 3)


class Sensors(unittest.TestCase):
    def test_two_sensors_same_band(self):
        s = belts.sensors({
            "adxl345": combine("seckit_ws_0732_adxl", "seckit_ws_0738_adxl"),
            "beacon": combine("seckit_ws_0732_beacon", "seckit_ws_0738_beacon")})
        self.assertTrue(s["agree"])
        self.assertAlmostEqual(s["spread"], 23., delta=1.5)
        self.assertEqual([x["chip"] for x in s["rows"]], ["adxl345", "beacon"])

    def test_two_sensors_different_bands(self):
        s = belts.sensors({"adxl345": compare("mercury_mc_1907_adxl"),
                           "beacon": compare("mercury_mc_1907_beacon")})
        self.assertFalse(s["agree"])
        self.assertIn("adxl345 says Excellent", s["note"])
        self.assertIn("beacon says Good", s["note"])
        self.assertIn("borderline", s["note"])

    def test_only_one_sensor_sees_the_runs_disagree(self):
        s = belts.sensors({
            "adxl345": combine("seckit_ws_0732_adxl", "seckit_ws_0738_adxl"),
            "beacon": combine("seckit_ws_0715_beacon", "seckit_ws_0722_beacon")})
        self.assertFalse(s["agree"])
        self.assertIn("mount", s["note"])
        self.assertIsNone(s["rows"][1]["health"])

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
        self.assertIn("How the score comes about", html)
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


class Settings(unittest.TestCase):
    def test_belt_repeats_is_an_allowed_argument(self):
        for cmd in ("test_belts", "collect"):
            self.assertIn("BELT_REPEATS", webapi.COMMANDS[cmd][1])
        self.assertNotIn("BELT_REPEATS", webapi.COMMANDS["test_shaper"][1])
        self.assertEqual(webapi.DEFAULT_SETTINGS["belt_repeats"], "")


if __name__ == "__main__":
    unittest.main()
