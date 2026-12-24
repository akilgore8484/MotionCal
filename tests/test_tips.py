"""0.42.0: tips from several tests together, hints from the shape of a curve,
and (0.42.1) what a Pulse test of an axis that barely moved is worth
(motioncal/tips.py, analysis/hints.py)."""
import json
import os
import re
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import numpy as np                                    # noqa: E402

from motioncal import report_sections, shaper_pick, tips   # noqa: E402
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
                     "mode": "pulse", "accel_per_hz": 60.}}, **kw)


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
        x = swept("x", (66., 100., 3.))
        out = self.texts([x, y])            # no mode stored: a Pulse test
        self.assertEqual(len(out), 1)
        self.assertIn("Y answered this Pulse test with only about 1/19 of "
                      "X's power", out[0])
        self.assertIn("Run the test with Sweep at the same spot", out[0])
        for t in (x, y):
            t["excitation"] = {"mode": "sweep", "accel_per_hz": 60.}
        out = self.texts([x, y])
        self.assertIn("much more weakly than X, with Sweep too", out[0])
        self.assertNotIn("less ringing", out[0])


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
            "mode": "pulse", "accel_per_hz": 90.}), swept("x", (66., 100., 4.)))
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


PULSE = {"mode": "pulse", "accel_per_hz": 75.}
SWEEP = {"mode": "sweep", "carrier": True, "accel_per_hz": 75.}


def rising(f0=66., top=100., stuck=False):
    """A response at 75 mm/s² per Hz that follows the test below its
    resonance (power rising with frequency), or one that stops following
    above 24 Hz. top: the resonance, in 1000."""
    y = tips.FOLLOWS * 75. ** 2 * F + 1000. * top / (
        1. + ((F - f0) / 4.) ** 2)
    return np.where(F > 24., y * 0.1, y) if stuck else y


class PulseCannotBeTrusted(unittest.TestCase):
    """0.42.1: no recommendation from a Pulse test that barely moved an axis."""
    def shaper(self, y, mode=PULSE, **kw):
        out = []
        for a, psd in (("x", rising()), ("y", y)):
            t = swept(a, (66., float(max(psd)), 4.), sweep=[5., 135.],
                      excitation=dict(mode), psd=psd, **kw)
            t["options"] = [
                {"id": "o0", "tier": "main", "role": "recommended",
                 "group": "recommended", "label": "Recommended"},
                {"id": "o1", "tier": "main", "role": "robust",
                 "group": "recommended", "label": "More robust"},
                {"id": "o2", "tier": "all", "role": None, "group": "type",
                 "label": "EI"}]
            t["recommend"] = {"id": "o0"}
            out.append(t)
        return {"tests": out, "both": {"y": {
            "chip": "both", "recommend": {"id": "o0"},
            "options": [dict(o) for o in out[1]["options"]]}}}

    def test_a_weak_axis(self):
        s = self.shaper(rising() / 20.)
        out = tips.mark_untrusted(s, True)
        self.assertEqual(list(out), ["y"])
        self.assertIn("about 1/20 of X's power", out["y"])
        self.assertIn("Run the test again with Sweep", out["y"])
        x, y = s["tests"]
        self.assertNotIn("untrusted", x)
        self.assertEqual(x["options"][0]["label"], "Recommended")
        for e in (y, s["both"]["y"]):
            self.assertEqual(e["untrusted"], out["y"])
            self.assertEqual([o["tier"] for o in e["options"]],
                             ["main", "all", "all"])
            self.assertEqual([o["role"] for o in e["options"]], [None] * 3)
            self.assertEqual(e["options"][0]["label"],
                             "Best fit of this recording")
            self.assertTrue(e["options"][0]["caution"])
        self.assertEqual(shaper_pick.both_lines("y", s["both"]["y"]), [])

    def test_an_axis_that_only_follows_or_less(self):
        """Tested alone, on any printer: the main peak is no more than the
        test's own movement."""
        for corexy in (True, False):
            s = self.shaper(rising(top=0.2, stuck=True))
            s["tests"] = s["tests"][1:]
            out = tips.mark_untrusted(s, corexy)
            self.assertEqual(list(out), ["y"], corexy)
            self.assertIn("moved hardly more than this Pulse test asked for",
                          out["y"])

    def test_nothing_but_the_20_hz_shoulder_is_left(self):
        """Stuck so firmly that the end of the following part is the peak."""
        t = self.shaper(rising(top=0., stuck=True))["tests"][1]
        t["main_peak"] = float(F[F <= 24.][-1])
        self.assertTrue(tips.is_stuck(t))
        # a real resonance that low stands out
        t = self.shaper(rising(f0=22., top=30.))["tests"][1]
        t["main_peak"] = 22.
        self.assertFalse(tips.is_stuck(t))

    def test_a_strongly_damped_resonance_high_up_is_not_stuck(self):
        """0.42.2: the firmware's spectrum rises with the frequency, not with
        its square; 0.42.1 called these stuck."""
        for f0, dz in ((60., .3), (90., .25), (110., .3)):
            u = F / f0
            gain = (1. + (2 * dz * u) ** 2) / (
                (1. - u * u) ** 2 + (2 * dz * u) ** 2)
            t = self.shaper(tips.FOLLOWS * 75. ** 2 * F * gain)["tests"][1]
            t["main_peak"] = f0
            self.assertAlmostEqual(tips.moved(t), 1. + 1. / (2 * dz) ** 2,
                                   delta=0.3)
            self.assertFalse(tips.is_stuck(t), (f0, dz))

    def test_healthy_or_sweep_is_left_alone(self):
        self.assertEqual(tips.mark_untrusted(self.shaper(rising()), True), {})
        self.assertEqual(tips.mark_untrusted(
            self.shaper(rising() / 20., mode=SWEEP), True), {})
        # another kind of printer: X and Y need not be alike
        s = self.shaper(rising() / 9.)
        self.assertEqual(tips.weak_axis(s)[0], "y")
        self.assertEqual(tips.mark_untrusted(s, False), {})

    def test_not_judged(self):
        t = self.shaper(rising(top=0.2, stuck=True))["tests"][1]
        self.assertTrue(tips.is_stuck(t))
        for change in ({"sweep": None}, {"sweep": [5., None]},
                       {"main_peak": None}, {"excitation": None},
                       {"freqs": [], "psd": []}):
            self.assertFalse(tips.is_stuck(dict(t, **change)), change)
        self.assertEqual(tips.mark_untrusted({"tests": [
            {"axis": "x", "chip": "a", "error": "recording too short"}]},
            True), {})
        self.assertEqual(tips.mark_untrusted({}, True), {})
        self.assertEqual(tips.mark_untrusted(None, True), {})

    def test_the_summary_says_no_recommendation(self):
        from motioncal import runs
        s = self.shaper(rising() / 20.)
        tips.mark_untrusted(s, True)
        s["tests"][1]["recommended"] = {"shaper": "ei", "freq": 60.}
        lines = runs.summary_lines({}, {"shaper": {"tests": s["tests"][1:]}})
        self.assertEqual(len([l for l in lines if "Shaper Y" in l]), 1)
        self.assertIn("No recommendation for Y", "\n".join(lines))


class NoCauseFromAnUntrustedRun(unittest.TestCase):
    def test_a_withdrawn_axis_is_not_compared(self):
        make = PulseCannotBeTrusted().shaper
        was = make(rising() / 20.)
        now = make(rising(f0=50.))
        for t in now["tests"]:
            t["main_peak"] = 50. if t["axis"] == "y" else 66.
        for a, b in ((now, was), (was, now)):
            self.assertEqual([t for t in tips.shaper_changes(
                a, b, "20261223-201208") if t["axis"] == "y"], [])


class PulseAgainstSweep(unittest.TestCase):
    def pair(self, sweep_top, pulse_top, f_pulse=66., a=75.):
        s = swept("y", (40., sweep_top, 4.), excitation=dict(SWEEP))
        p = swept("y", (f_pulse, pulse_top, 4.),
                  excitation=dict(PULSE, accel_per_hz=a))
        return {"tests": [s]}, {"tests": [p]}

    def test_much_stronger_in_sweep_is_drag(self):
        s, p = self.pair(1000., 5.)
        t, = tips.shaper_changes(s, p, "20261223-201208")
        self.assertIn("at its main peak, 40.0 Hz, Sweep reads about",
                      t["text"])
        self.assertIn("(2026-12-23 was made with Pulse)", t["text"])
        self.assertIn("look for drag", t["text"])
        self.assertNotIn("tension", t["text"])
        t, = tips.shaper_changes(p, s, "20261223-201208")   # the other order
        self.assertIn("(2026-12-23 was made with Sweep)", t["text"])

    def test_nothing_else_is_read_from_the_two_modes(self):
        s, p = self.pair(100., 90., f_pulse=43.)
        self.assertEqual(tips.shaper_changes(s, p, "20261223-201208"), [])

    def test_the_shaking_strength_is_allowed_for(self):
        s, p = self.pair(100., 25., f_pulse=40., a=25.)
        self.assertEqual(tips.shaper_changes(s, p, "20261223-201208"), [])

    def test_belts_of_two_modes_are_not_compared(self):
        now = belts(50., 51., sweep=dict(SWEEP))
        was = belts(66., 67., sweep=dict(PULSE))
        self.assertEqual(tips.belt_changes(now, was, "20261218-072517"), [])
        was = belts(66., 67., sweep=dict(SWEEP))
        self.assertEqual(len(tips.belt_changes(now, was, "20261218-072517")), 1)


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

    def test_an_old_run_is_not_used(self):
        self.run_dir("20260901-100000", ["belts"], {"belts": belts(60., 70.)})
        d = self.run_dir("20261223-100000", ["shaper_x", "shaper_y"])
        out = tips.make(d, META, self.results())
        self.assertNotIn("belts", out["tips"][0]["text"].lower())

    def test_nothing_to_say(self):
        d = self.run_dir("20261223-100000", ["axes"])
        self.assertEqual(tips.make(d, META, {"previous": {}}),
                         {"tips": []})

    def test_the_report(self):
        out = report_sections.sec_tips({"tips": [
            {"kind": "change", "where": "shaper", "axis": "x",
             "text": "X <moved>."}]})
        self.assertIn("Changed since the last test", out)
        self.assertIn("X &lt;moved&gt;.", out)
        self.assertEqual(report_sections.sec_tips({}), "")


if __name__ == "__main__":
    unittest.main()
