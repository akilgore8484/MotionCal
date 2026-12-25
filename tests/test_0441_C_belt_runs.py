"""0.44.1, helper C: repeat runs joined by their own numbers (BELT-03), the
per-peak change between runs shown (BELT-01), only like sweeps compared, a
rating from stored curves labelled and stamped, and the console line."""
import copy
import json
import unittest

import numpy as np

from motioncal import __version__, report, runs
from motioncal.analysis import belts

import test_0440_T_belt_props as T

F, curve = T.F, T.curve
M = [(60., 1.), (100., .4)]


def runs_of(seeds, peaks=M):
    return [(F, curve(peaks, noise=.02, seed=s)) for s in seeds]


class JoinedByNumber(unittest.TestCase):
    def test_a_hole_in_the_middle_pairs_the_right_runs(self):
        a = runs_of((1, 2, 3))
        b = [(F, curve(M, noise=.02, seed=4)),
             (F, curve([(60.6, 1.02), (100., .42)], noise=.02, seed=5))]
        r = belts.combine(a, b, fmin=5., fmax=135., ids_a=[1, 2, 3],
                          ids_b=[1, 3])
        self.assertEqual(r["repeats"], 2)
        self.assertEqual(r["repeat_ids"], [1, 3])
        self.assertEqual([x["run"] for x in r["repeat_scores"]], [1, 3])
        self.assertIn("run 2 of belt A had no partner run", r["left_out"])
        self.assertIn("run 2 of belt B is missing", r["left_out"])
        self.assertEqual(r["notes"][0], r["left_out"])
        # the same as giving the two complete pairs alone
        ref = belts.combine([a[0], a[2]], b, fmin=5., fmax=135.)
        self.assertEqual(r["rating"]["score"], ref["rating"]["score"])
        self.assertEqual([x["score"] for x in r["repeat_scores"]],
                         [x["score"] for x in ref["repeat_scores"]])
        np.testing.assert_allclose(r["psd_a"], ref["psd_a"])

    def test_without_numbers_it_is_as_before(self):
        r = belts.combine(runs_of((1, 2, 3)), runs_of((4, 5)), fmin=5.,
                          fmax=135.)
        self.assertEqual(r["left_out"], "run 3 of belt A had no partner run "
                         "of the other belt and was left out")
        self.assertEqual(r["repeat_ids"], [1, 2])

    def test_a_number_twice_is_not_used(self):
        r = belts.combine(runs_of((1, 2, 3)), runs_of((4, 5)), fmin=5.,
                          fmax=135., ids_a=[1, 2, 2], ids_b=[1, 2])
        self.assertEqual(r["repeats"], 1)
        self.assertEqual(r["repeat_ids"], [1])
        self.assertIn("belt A has more than one recording marked run 2, so "
                      "none of them was used", r["left_out"])
        self.assertIn("run 2 of belt B had no partner run", r["left_out"])

    def test_no_complete_pair_no_rating(self):
        r = belts.combine(runs_of((1, 2)), runs_of((4, 5)), fmin=5.,
                          fmax=135., ids_a=[1, 2], ids_b=[3, 4])
        self.assertIs(r["rated"], False)
        self.assertIsNone(r["health"])
        self.assertEqual(r["verdict"], belts.INCOMPLETE)
        self.assertEqual(r["rating"]["verdict"], belts.INCOMPLETE)
        self.assertIsNone(r["rating"]["score"])
        self.assertIn("belt A has runs 1, 2, belt B runs 3, 4",
                      r["rating"]["text"])
        r = belts.combine(runs_of((1, 2)), runs_of((4, 5)), fmin=5.,
                          fmax=135., ids_a=[1, 1], ids_b=[2, 2])
        self.assertIn("belt A has run 1, belt B run 2", r["rating"]["text"])
        self.assertEqual(r["pairs"], [])
        self.assertTrue(len(r["psd_a"]) and len(r["psd_b"]))
        json.dumps(runs.clean(r), default=runs._json_default)
        with self.assertRaises(ValueError):
            belts.combine([], runs_of((4,)), fmin=5., fmax=135.)

    def test_two_sensors_one_without_a_complete_pair(self):
        ok = belts.combine(runs_of((1, 2)), runs_of((4, 5)), fmin=5.,
                           fmax=135.)
        no = belts.combine(runs_of((1, 2)), runs_of((4, 5)), fmin=5.,
                           fmax=135., ids_a=[1, 2], ids_b=[3, 4])
        s = belts.sensors({"adxl345": ok, "lis2dw": no})
        self.assertEqual(s["no_pair"], ["lis2dw"])
        self.assertIs(s["agree"], False)
        self.assertIn("no complete pair of runs", s["note"])
        self.assertIn("the rating comes from the other sensor alone", s["note"])
        self.assertNotIn("disagree", s["note"])
        s = belts.sensors({"adxl345": no, "lis2dw": no})
        self.assertIn("there is nothing to rate", s["note"])

    def test_run_numbers_in_the_notes_are_the_recordings_own(self):
        a = [(F, curve(M)), (F, curve(M)), (F, curve([(60., 1.), (100., 1.)]))]
        b = [(F, curve(M))] * 3
        r = belts.combine(a, b, fmin=5., fmax=135., ids_a=[2, 4, 7],
                          ids_b=[2, 4, 7])
        self.assertEqual(r["verdict"], belts.UNSTABLE)
        st = r["stability"]["a"]
        self.assertTrue(set(st["runs"]) <= {2, 4, 7}, st)
        self.assertEqual(st["differs"]["stronger_run"], 7)
        self.assertIn("run 7 has", " ".join(r["notes"]))
        flat = belts.combine([(F, curve(M)), (F, np.zeros(len(F)))],
                             [(F, curve(M))] * 2, fmin=5., fmax=135.,
                             ids_a=[3, 5], ids_b=[3, 5])
        self.assertIn("Run 5 of belt A is flat", flat["rating"]["text"])


class PeakChangeBetweenRuns(unittest.TestCase):
    def test_shown_not_gated(self):
        # power moves from the 60 Hz peak to the 100 Hz one; whole sweep and
        # shape still agree, so the runs count as stable and are rated
        r1 = curve([(60., 1.0), (100., .30)])
        r2 = curve([(60., .85), (100., .45)])
        rep = belts.repeatability([(F, r1), (F, r2)], 5., 135., ids=[1, 2])
        self.assertTrue(rep["stable"] and rep["level_stable"])
        self.assertAlmostEqual(rep["peak_ratio"]["ratio"], 1.48, delta=.05)
        self.assertAlmostEqual(rep["peak_ratio"]["hz"], 100., delta=.5)
        self.assertEqual(rep["peak_ratio"]["runs"], [2, 1])
        c = belts.combine([(F, r1), (F, r2)], [(F, r1), (F, r2)], fmin=5.,
                          fmax=135.)
        self.assertTrue(c["rated"])
        t = {x["name"]: x for x in c["rating"]["terms"]}["repeatability"]
        self.assertEqual(t["effect"], 0.)
        self.assertAlmostEqual(t["peak_ratio"], 1.48, delta=.05)
        self.assertIn(t["peak_belt"], ("A", "B"))
        self.assertIn("at a single peak a belt's level changed at most 1.4",
                      t["text"])
        self.assertTrue(t["text"].endswith("; shown, not scored"))

    def test_a_stored_agreement_without_it_reads_as_before(self):
        rat = {"terms": [{"name": "repeatability", "text": "", "value": None}]}
        st = {"r": .99, "level_ratio": 1.02}
        belts.set_repeatability(rat, st, dict(st), 2)
        self.assertNotIn("single peak", rat["terms"][0]["text"])
        self.assertNotIn("peak_ratio", rat["terms"][0])


def rec(rep, path="x.npz", **info):
    base = {"chip": "adxl345", "repeat": rep, "fmin": 5., "fmax": 135.,
            "hz_per_sec": 1., "accel_per_hz": 60., "point": [150., 150.],
            "plan": {"mode": "sweep", "carrier": True}}
    base.update(info)
    if base.get("repeat") is None:
        base.pop("repeat")
    return (F, curve(M), curve(M), base)


class LikeSweepsOnly(unittest.TestCase):
    def test_repeat_number_from_the_recording_or_its_name(self):
        self.assertEqual(runs._repeat_of({"repeat": 3}, "shaper_a_adxl_r9.npz"), 3)
        self.assertEqual(runs._repeat_of({}, "/x/raw/shaper_a_adxl_r2.npz"), 2)
        self.assertEqual(runs._repeat_of({"repeat": "?"}, "shaper_a_adxl.npz"), 1)
        self.assertEqual(runs._repeat_of({"repeat": 0}, "shaper_b_adxl_r4.npz"), 4)

    def test_a_recording_swept_otherwise_is_left_out(self):
        a = [rec(2), rec(1)]
        b = [rec(1), rec(2, hz_per_sec=2.)]
        for x in a + b:
            x[3]["_repeat"] = x[3]["repeat"]
        ka, kb, notes, dropped = runs._same_sweeps(a, b)
        self.assertEqual([x[3]["_repeat"] for x in ka], [1, 2])
        self.assertEqual([x[3]["_repeat"] for x in kb], [1])
        self.assertEqual(notes, ["run 2 of belt B was recorded with other "
                                 "sweep settings than the rest and was left "
                                 "out"])
        self.assertEqual(dropped, {"A": {}, "B": {2: "recorded with other "
                                                  "sweep settings than the rest"}})
        # combine then says left out and why, not "missing" (R3-9)
        r = belts.combine([x[:2] for x in ka], [x[:2] for x in kb], fmin=5.,
                          fmax=135., ids_a=[1, 2], ids_b=[1], dropped=dropped)
        self.assertIn("run 2 of belt A had no partner run of the other belt "
                      "and was left out (run 2 of belt B was left out: "
                      "recorded with other sweep settings than the rest)",
                      r["left_out"])
        self.assertNotIn("missing", r["left_out"])

    def test_belts_swept_differently_are_not_compared(self):
        a = [rec(1), rec(2)]
        b = [rec(1, fmax=120.), rec(2, fmax=120.)]
        for x in a + b:
            x[3]["_repeat"] = x[3]["repeat"]
        self.assertEqual(runs._same_sweeps(a, b)[:2], ([], []))
        r = belts.incomplete(a[0][:2], b[0][:2], 5., 135., "No rating: x.")
        self.assertIs(r["rated"], False)
        self.assertIsNone(r["rating"]["score"])
        self.assertEqual(r["rating"]["text"], "No rating: x.")

    def test_a_point_a_millimetre_off_is_the_same_sweep(self):
        a = [rec(1, point=[150.4, 149.98])]
        b = [rec(1, point=[150.6, 150.0])]
        for x in a + b:
            x[3]["_repeat"] = 1
        ka, kb, notes, dropped = runs._same_sweeps(a, b)
        self.assertEqual((len(ka), len(kb), notes), (1, 1, []))


class ThroughTheRunFolder(unittest.TestCase):
    def test_a_sweep_missing_in_the_middle(self):
        import os
        import shutil
        import tempfile
        import test_belt_rules as R
        root = tempfile.mkdtemp(prefix="mc0441c-rf-")
        try:
            d = os.path.join(root, "20261225-120000")
            os.makedirs(os.path.join(d, runs.RAW))
            # belt A (file axis "b") runs 1, 2, 3; belt B (axis "a") 1 and 3
            for axis, diag, reps in (("b", R.BELT_A, (1, 2, 3)),
                                     ("a", R.BELT_B, (1, 3))):
                for k in reps:
                    t, xyz = R.belt_recording(R.two_modes(60.), diag, 1.,
                                              seed=10 * k + (axis == "a"))
                    runs.save_npz(os.path.join(
                        d, runs.RAW, "shaper_%s_adxl345%s.npz"
                        % (axis, "_r%d" % k if k > 1 else "")),
                        {"t": t, "xyz": xyz},
                        {"chip": "adxl345", "axis": axis, "repeat": k,
                         "fmin": 5., "fmax": 135., "accel_per_hz": 60.,
                         "hz_per_sec": 1.})
            r = runs.analyze_belts(d, {}, None)["adxl345"]
        finally:
            shutil.rmtree(root, ignore_errors=True)
        self.assertEqual(r["repeat_ids"], [1, 3])
        self.assertEqual([x["run"] for x in r["repeat_scores"]], [1, 3])
        self.assertIn("run 2 of belt A had no partner run of the other belt "
                      "and was left out (run 2 of belt B is missing)",
                      r["notes"])
        self.assertTrue(r["rated"])


class FromStoredLabelled(unittest.TestCase):
    def stored(self):
        r = belts.combine(runs_of((1, 2)), runs_of((3, 4),
                                                  [(61.5, 1.), (100., .4)]),
                          fmin=5., fmax=135.)
        r = json.loads(json.dumps(runs.clean(r), default=runs._json_default))
        r.pop("rating")
        return r

    def test_stamped_and_said_in_report_and_console(self):
        b = self.stored()
        rt = belts.stored_rating(b)
        self.assertTrue(rt["from_stored"])
        self.assertEqual(rt["computed_by"], __version__)
        self.assertEqual(rt["version"], belts.RATING_VERSION)
        res = {"run_id": "20261225-000001", "belts": {"adxl345": b},
               "summary": []}
        html = report.render({"run_id": "20261225-000001"}, copy.deepcopy(res))
        self.assertIn("Rated from the curves stored with this run (by "
                      "MotionCal %s, rating rules version 2)" % __version__, html)
        self.assertIn("data-rating-sum", html)
        lines = [x for x in runs.summary_lines({}, copy.deepcopy(res))
                 if x.startswith("Belts")]
        self.assertIn(", rated from the curves stored with this run.",
                      lines[0])
        self.assertTrue(lines[1].startswith(
            "Belts (adxl345), how the rating is worked out: 100"))

    def test_fresh_rating_has_no_label(self):
        r = belts.combine(runs_of((1, 2)), runs_of((3, 4)), fmin=5., fmax=135.)
        r = json.loads(json.dumps(runs.clean(r), default=runs._json_default))
        res = {"run_id": "20261225-000002", "belts": {"adxl345": r},
               "summary": []}
        html = report.render({"run_id": "20261225-000002"}, res)
        self.assertNotIn("data-rating-stored", html)
        self.assertNotIn("computed_by", r["rating"])

    def test_report_points_have_one_decimal(self):
        r = belts.compare(F, curve([(62., 1.), (95., .4)]),
                          curve([(62., 1.26), (95., .4)]), fmin=5., fmax=135.)
        r = json.loads(json.dumps(runs.clean(r), default=runs._json_default))
        html = report.render({"run_id": "x"}, {"run_id": "x",
                                                "belts": {"adxl345": r}})
        self.assertIn("-0.2", html)
        self.assertIn("100 - 0.2 (level 1.26x) = 99.8, rounded to 100", html)


if __name__ == "__main__":
    unittest.main()
