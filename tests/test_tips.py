"""0.42.0: tips from several tests together, hints from the shape of a curve,
and the text behind "Copy for AI" (motioncal/tips.py, analysis/hints.py)."""
import json
import os
import re
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import numpy as np                                    # noqa: E402

from motioncal import report_sections, tips           # noqa: E402
from motioncal.analysis import hints                  # noqa: E402

F = np.arange(5., 200., 1.5)


def bumps(*ps, floor=0.):
    """(frequency, height, half width) ..."""
    y = np.full(len(F), float(floor))
    for f0, h, w in ps:
        y += h / (1. + ((F - f0) / w) ** 2)
    return y


def swept(axis, *ps, chip="adxl345", damping=0.05, **kw):
    peaks = [{"freq": p[0], "psd": p[1], "rel": 1.} for p in ps]
    return dict({"axis": axis, "chip": chip, "freqs": F, "psd": bumps(*ps),
                 "peaks": peaks, "main_peak": max(ps, key=lambda p: p[1])[0],
                 "damping": damping, "hints": [], "excitation": {
                     "mode": "vibration", "accel_per_hz": 60.}}, **kw)


def belts(a, b, verdict="Good", chip="adxl345", **kw):
    return {chip: dict({"verdict": verdict, "similarity": 0.96, "unpaired_a": [],
                        "unpaired_b": [], "pairs": [
                            {"a_hz": a, "b_hz": b, "a_psd": 1.}]}, **kw)}


META = {"discovery": {"kinematics": "limited_corexy"}}


class Shape(unittest.TestCase):
    def peaks(self, *ps):
        return [{"freq": f, "psd": h} for f, h, _w in ps]

    def test_two_peaks_close_together(self):
        ps = [(60., 100., 4.), (75., 70., 4.)]
        out = hints.shape(F, bumps(*ps), self.peaks(*ps))
        self.assertEqual(len(out), 1)
        self.assertIn("unequal belt tension", out[0])
        self.assertIn("60 and 75 Hz", out[0])

    def test_a_gap_that_drops_to_nothing(self):
        ps = [(60., 100., 1.), (80., 90., 1.)]
        out = hints.shape(F, bumps(*ps), self.peaks(*ps))
        self.assertEqual(len(out), 1)
        self.assertIn("also come from a worn or rough bearing", out[0])

    def test_far_apart_or_small_is_nothing(self):
        for ps in ([(60., 100., 4.), (110., 90., 4.)],
                   [(60., 100., 4.), (75., 40., 4.)], [(60., 100., 4.)]):
            self.assertEqual(hints.shape(F, bumps(*ps), self.peaks(*ps)), [])
        self.assertEqual(hints.shape(F, bumps((60., 1., 4.)), []), [])

    def test_ragged(self):
        ps = [(60., 100., 1.)] + [(20. + 18. * i, 12., 1.) for i in range(7)]
        out = hints.shape(F, bumps(*ps), self.peaks(*ps))
        self.assertTrue(any("ragged" in h for h in out), out)


class Together(unittest.TestCase):
    def texts(self, tests, b=None, when="this run", meta=META):
        return [t["text"] for t in tips.together(meta, {"tests": tests}, b, when)]

    X, Y = swept("x", (66., 100., 6.), damping=0.09), swept("y", (60., 80., 3.))

    def test_a_wide_peak_and_belts_that_match(self):
        t, = self.texts([self.X, self.Y], belts(66.2, 67.0))
        self.assertIn("Only the X peak is wide", t)
        self.assertIn("The belts match (this run), so uneven belt tension is "
                      "not the likely cause", t)

    def test_a_wide_peak_and_belts_that_differ(self):
        t, = self.texts([self.X, self.Y], belts(62., 70., "Acceptable"))
        self.assertIn("up to 8.0 Hz apart", t)
        self.assertIn("belt A is the lower one", t)

    def test_in_between_says_nothing_of_the_belts(self):
        t, = self.texts([self.X, self.Y], belts(66., 68.5, "Acceptable"))
        self.assertNotIn("belts", t)

    def test_nothing_wide_nothing_said(self):
        self.assertEqual(self.texts([swept("x", (66., 100., 3.)), self.Y],
                                    belts(66., 66.5)), [])

    def test_both_wide(self):
        t, = self.texts([self.X, swept("y", (60., 80., 5.), damping=0.08)])
        self.assertIn("Both main peaks are wide", t)

    def test_other_printers_get_none(self):
        self.assertEqual(self.texts([self.X, self.Y], belts(66., 67.), meta={
            "discovery": {"kinematics": "cartesian"}}), [])

    def test_a_wide_peak_is_not_a_weak_axis(self):
        """Nine times the power because of a third of the damping."""
        x = swept("x", (66., 100., 3.), damping=0.03)
        y = swept("y", (60., 11., 9.), damping=0.09)
        self.assertIsNone(tips.weak_axis({"tests": [x, y]}))

    def test_belts_tested_after_the_shaper(self):
        t = tips.together(META, {"tests": [self.X, self.Y]},
                          belts(66.2, 67.0), "this run", True)[0]["text"]
        self.assertIn("run it again before looking further", t)
        self.assertNotIn("not the likely cause", t)

    def test_belt_runs_that_disagree_say_nothing(self):
        t, = self.texts([self.X, self.Y], belts(60., 70., "Runs disagree"))
        self.assertNotIn("belts", t)

    def test_a_weak_axis(self):
        y = swept("y", (80., 5., 3.))
        out = self.texts([swept("x", (66., 100., 3.)), y])
        self.assertEqual(len(out), 1)
        self.assertIn("Y answers the test much more weakly than X", out[0])


class Changes(unittest.TestCase):
    def one(self, now, was):
        return [t["text"] for t in tips.shaper_changes(
            {"tests": [now]}, {"tests": [was]}, "20261218-072517")]

    def test_a_peak_that_moved(self):
        t, = self.one(swept("x", (60., 100., 4.)), swept("x", (66., 100., 4.)))
        self.assertIn("X (adxl345), compared with 2026-12-18: the main peak is "
                      "at 60.0 Hz; it was at 66.0 Hz", t)
        self.assertIn("lost tension", t)

    def test_a_peak_that_got_wider(self):
        t, = self.one(swept("x", (66., 100., 8.)), swept("x", (66., 100., 4.)))
        self.assertRegex(t, r"(1\.[89]|2\.[01]) times as wide")
        self.assertNotIn("different settings", t)

    def test_two_peaks_that_changed_places_have_not_moved(self):
        a = swept("x", (45., 100., 3.), (60., 97., 3.))
        b = swept("x", (45., 97., 3.), (60., 100., 3.))
        self.assertEqual(self.one(b, a), [])

    def test_made_with_other_settings(self):
        t, = self.one(swept("x", (60., 100., 4.), excitation={
            "accel_per_hz": 90.}), swept("x", (66., 100., 4.)))
        self.assertIn("different settings", t)

    def test_the_same_or_another_sensor(self):
        a = swept("x", (66., 100., 4.))
        self.assertEqual(self.one(a, swept("x", (67.5, 100., 4.4))), [])
        self.assertEqual(self.one(a, swept("x", (50., 100., 4.),
                                          chip="beacon")), [])

    def test_belts(self):
        f = lambda a, b: tips.belt_changes(belts(*a), belts(*b), "20261218-072517")
        out = f((60., 61.), (66., 67.))
        self.assertIn("lower than on 2026-12-18", out[0]["text"])
        self.assertEqual(f((60., 67.), (66., 67.)), [])     # one belt only
        self.assertEqual(f((65., 66.), (66., 67.)), [])


class InARun(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def run_dir(self, rid, done, results=None, **meta):
        d = os.path.join(self.tmp.name, rid)
        os.mkdir(d)
        with open(os.path.join(d, "meta.json"), "w") as f:
            json.dump(dict({"run_id": rid, "done": done}, **meta), f)
        if results is not None:
            with open(os.path.join(d, "results.json"), "w") as f:
                json.dump(results, f)
        return d

    def results(self):
        return {"shaper": {"tests": [
            swept("x", (66., 100., 6.), damping=0.09),
            swept("y", (60., 80., 3.))]}, "previous": {}}

    def test_the_newest_belt_run_is_used_and_named(self):
        self.run_dir("20261210-100000", ["belts"], {"belts": belts(60., 70.)})
        self.run_dir("20261220-100000", ["belts"], {"belts": belts(66., 66.5)})
        self.run_dir("20261221-100000", ["belts"], {"belts": {}})    # empty
        d = self.run_dir("20261223-100000", ["shaper_x", "shaper_y"])
        self.run_dir("20261224-100000", ["belts"], {"belts": belts(60., 70.)})
        out = tips.make(d, dict(META, run_id="20261223-100000"), self.results())
        self.assertIn("The belts match (tested on 2026-12-20)",
                      out["tips"][0]["text"])
        self.assertIn("Belt comparison (2026-12-20)", out["ai_text"])

    def test_an_old_run_is_not_used(self):
        self.run_dir("20260901-100000", ["belts"], {"belts": belts(60., 70.)})
        d = self.run_dir("20261223-100000", ["shaper_x", "shaper_y"])
        out = tips.make(d, META, self.results())
        self.assertNotIn("belts", out["tips"][0]["text"].lower())

    def test_nothing_to_say(self):
        d = self.run_dir("20261223-100000", ["axes"])
        self.assertEqual(tips.make(d, META, {"previous": {}}),
                         {"tips": [], "ai_text": None})

    def test_the_text_holds_no_paths_names_or_addresses(self):
        d = self.run_dir("20261223-100000", ["shaper_x", "shaper_y"])
        meta = dict(META, run_id="20261223-100000", hostname="voron-host",
                    klipper_path="/home/pi/klipper", software_version="v0.13")
        t = tips.make(d, meta, self.results())["ai_text"]
        self.assertTrue(t.startswith("I ran motion calibration tests"))
        self.assertNotIn("voron-host", t)
        self.assertNotIn("/home", t)
        self.assertNotIn(self.tmp.name, t)
        self.assertIsNone(re.search(r"\d+\.\d+\.\d+\.\d+", t))
        self.assertLess(len(t), 9000)
        self.assertIn("X axis, sensor adxl345", t)
        json.dumps(t)

    def test_the_report(self):
        out = report_sections.sec_tips({"tips": [
            {"kind": "change", "where": "shaper", "axis": "x",
             "text": "X <moved>."}]})
        self.assertIn("Changed since the last test", out)
        self.assertIn("X &lt;moved&gt;.", out)
        self.assertEqual(report_sections.sec_tips({}), "")


if __name__ == "__main__":
    unittest.main()
