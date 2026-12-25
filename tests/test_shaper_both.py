"""0.41.0, second round: one answer from two sensors on one axis.

A run that recorded an axis with two sensors gets, beside the two results,
one more (results.shaper.both[axis]): every row the two results offer,
worked out again on BOTH recordings by the installed firmware's own code and
at each sensor's main peak, with the worse of the two figures, and then the
same choosing as for one sensor. See development notes 0.41.0, KALICO2.

* the mechanism in choose(): a type can carry a fit from each sensor;
* combine() and runs.analyze_shapers on test signals through stock
  Klipper's real fit: two sensors that agree, two that disagree, and a row
  that is good on one sensor only;
* one sensor: nothing changes, and there is no "both" key;
* the same on Kalico bleeding edge, in a process of its own;
* the numbers of the owner's two-sensor run
  (tests/data/shaper_both_0410.json: derived figures, no recordings);
* summary lines and report.
"""
import json
import os
import re
import sys
import tempfile
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from motioncal import report_sections, runs, shaper_pick   # noqa: E402
from motioncal.analysis import shaper_fit                   # noqa: E402
import test_shaper_damping as td                             # noqa: E402
import test_shaper_peak as tp                                # noqa: E402
import test_shaper_kalico as tk                              # noqa: E402

KLIPPER, KALICO = tk.KLIPPER, tk.KALICO
HAVE_KLIPPER, HAVE_KALICO = tk.have(KLIPPER), tk.have(KALICO)
R = tp.R


class ATypeCanCarryAFitFromEachSensor(unittest.TestCase):
    """choose(): type_picks may hold a list per type. The fits count as
    versions of the type, like Kalico's classic and smooth one."""

    def choose(self, picks, fw, extra=(), policy=None, accel=None):
        curves = {}
        for rs in picks.values():
            for r in (rs if isinstance(rs, list) else [rs]):
                curves.setdefault(r.name, []).append(r)
        for r in extra:
            curves.setdefault(r.name, []).append(r)
        return shaper_fit.choose(curves, {"shaper": fw.name, "freq": fw.freq},
                                 accel, "Klipper", type_picks=picks,
                                 at_peak=lambda r: r.peak, peak_hz=None,
                                 policy=policy)

    def test_of_the_good_ones_the_less_smoothing(self):
        a = R("mzv", 50.0, 1.0, 0.090, 7000, peak=1.0)      # from sensor A
        b = R("mzv", 52.0, 2.0, 0.083, 7600, peak=2.0)      # from sensor B
        ei = R("ei", 60.0, 0.5, 0.100, 6000, peak=1.0)
        o, rec = self.choose({"mzv": [a, b], "ei": [ei]}, a)
        row = tp.rec_row(o, rec)
        self.assertEqual((row["shaper"], row["freq"]), ("mzv", 52.0))

    def test_a_fit_that_fails_on_one_sensor_is_passed_over(self):
        a = R("mzv", 50.0, 9.0, 0.090, 7000, peak=1.0)      # 9 % on the other sensor
        b = R("mzv", 56.0, 4.0, 0.075, 8400, peak=3.0)
        ei = R("ei", 60.0, 0.5, 0.100, 6000, peak=1.0)
        o, rec = self.choose({"mzv": [a, b], "ei": [ei]}, a)
        row = tp.rec_row(o, rec)
        self.assertEqual((row["shaper"], row["freq"]), ("mzv", 56.0))
        o, rec = self.choose({"mzv": [a, R("mzv", 56.0, 6.0, 0.075, 8400, peak=3.0)],
                              "ei": [ei]}, a)
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "ei")

    def test_one_fit_per_type_is_as_it_always_was(self):
        rs = [R("mzv", 50.0, 1.0, 0.090, 7000, peak=1.0),
              R("ei", 60.0, 0.5, 0.100, 6000, peak=1.0)]
        one = self.choose({r.name: r for r in rs}, rs[0])
        lst = self.choose({r.name: [r] for r in rs}, rs[0])
        self.assertEqual(one, lst)

    def test_a_firmware_result_is_a_tuple_and_still_one_fit(self):
        """Kalico's results are named tuples: a tuple must not be taken for
        a list of fits."""
        import collections
        T = collections.namedtuple("T", "name freq vibrs smoothing max_accel score")
        rs = [T("mzv", 50.0, 0.01, 0.090, 7000., 0.001), T("ei", 60.0, 0.005, 0.1, 6000., 0.001)]
        curves = {r.name: [r] for r in rs}
        o, rec = shaper_fit.choose(curves, {"shaper": "mzv", "freq": 50.0}, None, "Kalico",
                                   type_picks={r.name: r for r in rs})
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "mzv")

    def test_on_a_score_firmware_least_smoothing_of_those_good_on_both(self):
        a = R("smooth_mzv", 42.0, 1.6, 0.1194, 5000, peak=6.1)       # 6.1 on the other sensor
        b = R("smooth_mzv", 43.5, 1.0, 0.1130, 5300, peak=4.0)
        c = R("smooth_2hump_ei", 42.5, 0.5, 0.1377, 4400, peak=2.7)
        fw = R("smooth_zvd_ei", 45.0, 0.3, 0.181, 3300, peak=0.3)
        o, rec = self.choose({"smooth_mzv": [a, b], "smooth_2hump_ei": [c],
                              "smooth_zvd_ei": [fw]}, fw, policy=shaper_fit.score_policy())
        row = tp.rec_row(o, rec)
        self.assertEqual((row["shaper"], row["freq"]), ("smooth_mzv", 43.5))
        rob = next(x for x in o if x["role"] == "robust")
        self.assertEqual(rob["shaper"], "smooth_zvd_ei")
        b.peak = 5.6                                     # now neither SMOOTH_MZV fit is good on both
        o, rec = self.choose({"smooth_mzv": [a, b], "smooth_2hump_ei": [c],
                              "smooth_zvd_ei": [fw]}, fw, policy=shaper_fit.score_policy())
        self.assertEqual(tp.rec_row(o, rec)["shaper"], "smooth_2hump_ei")


def sensor(modes, seed, gain=1., fs=3155., noise=30.):
    t, xyz = td.recording(modes, fs=fs, noise=noise, seed=seed)
    return t, xyz * gain


def fit_both(sensors, accel=10000., kf=None, policy=None):
    """[(chip, t, xyz)] -> ({chip: fit}, combine's result)"""
    kf = kf or td.kfit()
    fs, single = [], {}
    with kf.reuse():                    # as runs.analyze_shapers does
        for chip, t, xyz in sensors:
            cd = kf.psd(t, xyz)
            r = shaper_fit.fit(kf, cd, sweep_max=135., scv=5., printer_accel=accel)
            single[chip] = r
            fs.append({"chip": chip, "cd": cd, "fit": r})
        return single, shaper_fit.combine(kf, fs, scv=5., printer_accel=accel, policy=policy)


@unittest.skipUnless(HAVE_KLIPPER, "Klipper not available")
class TwoSensorsOnStockKlipper(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if td.kfit().flavour() != "klipper":
            raise unittest.SkipTest("another firmware is loaded in this process")
        one = [(60., 0.06, 1.)]
        # the same resonance seen by two sensors (another gain, other noise)
        cls.agree = fit_both([("adxl345", *sensor(one, 0)), ("beacon", *sensor(one, 1, gain=0.8))])
        # two sensors that do not see the same main resonance
        cls.apart = fit_both([("adxl345", *sensor([(45., 0.05, 1.)], 0)),
                              ("beacon", *sensor([(52., 0.05, 1.)], 1))])
        # the second sensor also sees a resonance at 110 Hz (the main peak
        # stays at 50 Hz on both)
        cls.second = fit_both([("adxl345", *sensor([(50., 0.05, 1.)], 0)),
                               ("beacon", *sensor([(50., 0.05, 1.), (110., 0.04, 0.35)], 1))])

    def rec(self, b):
        return next(o for o in b["options"] if o["id"] == b["recommend"]["id"])

    def test_two_that_agree(self):
        single, b = self.agree
        row = self.rec(b)
        a = shaper_fit.recommended_row(single["adxl345"])
        c = shaper_fit.recommended_row(single["beacon"])
        self.assertEqual(a["shaper"], "mzv")
        self.assertEqual(c["shaper"], "mzv")
        self.assertEqual(row["shaper"], "mzv")
        self.assertTrue(min(a["freq"], c["freq"]) - 0.01 <= row["freq"] <= max(a["freq"], c["freq"]) + 0.01)
        self.assertTrue(b["agree"])
        self.assertLess(b["spread_hz"], b["agree_hz"])
        self.assertEqual(b["notes"], [])
        self.assertFalse(b["none_good"])
        self.assertEqual(b["figure"], "share")
        self.assertEqual([s["chip"] for s in b["sensors"]], ["adxl345", "beacon"])
        self.assertLessEqual(row["vibrations_pct"], 5.0)
        self.assertLessEqual(row["at_peak_pct"], 5.0)

    def test_every_row_has_the_worse_of_the_two_figures(self):
        _single, b = self.agree
        for r in b["options"] + b["shapers"] + [b["recommended"]]:
            self.assertEqual(len(r["figs"]), 2)
            self.assertEqual(len(r["at_peaks"]), 2)
            self.assertAlmostEqual(r["vibrations_pct"], max(r["figs"]), delta=0.006)
            self.assertEqual(r["at_peak_pct"], max(r["at_peaks"]))
            self.assertIsInstance(r["from"], list)
        self.assertTrue(any(r["from"] == ["adxl345", "beacon"] or len(r["from"]) == 1
                            for r in b["shapers"]))

    def test_the_rows_are_the_sensors_own_rows(self):
        single, b = self.agree
        have = set((r["shaper"], r["freq"]) for r in b["shapers"])
        for chip, r in single.items():
            for s in r["shapers"]:
                self.assertIn((s["shaper"], s["freq"]), have, chip)
            for o in r["options"]:
                self.assertIn((o["shaper"], o["freq"]), have, chip)
        offered = set()
        for r in single.values():
            offered |= set((s["shaper"], s["freq"]) for s in r["shapers"] + r["options"] + [r["recommended"]])
        self.assertEqual(have, offered)          # nothing fitted anew

    def test_a_row_is_the_firmwares_own_figure_on_each_recording(self):
        """With one damping for both: the mean of the sensors'."""
        kf = td.kfit()
        single, b = self.agree
        z = [single[c]["design_damping"] for c in ("adxl345", "beacon")]
        self.assertAlmostEqual(b["design_damping"], sum(z) / 2., places=9)
        self.assertEqual(b["damping"], b["design_damping"])
        row = self.rec(b)
        t, xyz = sensor([(60., 0.06, 1.)], 1, gain=0.8)
        cd = kf.psd(t, xyz)
        cd.normalize_to_frequencies()
        r = kf.one(cd, row["shaper"], row["freq"], b["design_damping"], 5., 202.5)
        self.assertAlmostEqual(100. * float(r.vibrs), row["figs"][1], delta=0.006)
        for i, s in enumerate(b["sensors"]):
            v = shaper_fit.left_at_peak(kf, row["shaper"], row["freq"], b["design_damping"],
                                        s["main_peak"], s["damping"])
            self.assertAlmostEqual(v, row["at_peaks"][i], delta=0.051)

    def test_two_that_disagree_get_a_plain_sentence(self):
        single, b = self.apart
        self.assertFalse(b["agree"])
        self.assertAlmostEqual(b["spread_hz"], 7., delta=1.6)
        self.assertAlmostEqual(b["agree_hz"], 1.5 * 3155. / 2048., delta=0.05)   # 1.5 steps
        self.assertEqual(len([n for n in b["notes"] if "apart" in n]), 1)
        note = b["notes"][0]
        self.assertRegex(note, r"^The sensors put the main peak \d+\.\d Hz apart "
                               r"\(adxl345 4\d\.\d Hz, beacon 5\d\.\d Hz\), more than")
        self.assertIn("they may not be seeing the same resonance", note)
        # each sensor's own MZV covers that sensor's peak and leaves a lot of
        # the other's (stock Klipper's own figure is kinder: 2.9 and 6.5 %)
        row = self.rec(b)
        for chip, i in (("adxl345", 1), ("beacon", 0)):
            own = shaper_fit.recommended_row(single[chip])
            self.assertEqual(own["shaper"], "mzv")
            mine = next(r for r in b["shapers"] if r["shaper"] == "mzv" and r["freq"] == own["freq"])
            self.assertEqual(mine["from"], [chip])
            self.assertLess(mine["at_peaks"][1 - i], 2.)
            self.assertGreater(mine["at_peaks"][i], 6., (chip, mine))
            self.assertNotEqual((row["shaper"], row["freq"]), (mine["shaper"], mine["freq"]))
        # what is recommended holds on both recordings, and says why
        self.assertEqual(row["shaper"], "ei")
        self.assertLessEqual(max(row["figs"]), 5.0)
        self.assertLessEqual(max(row["at_peaks"]), 6.0)
        self.assertRegex(row["why"], r"^MZV leaves \d+\.\d % at the main peak; EI leaves "
                                     r"\d\.\d % with less smoothing\.$")

    def test_a_row_that_is_good_on_one_sensor_only(self):
        single, b = self.second
        a = shaper_fit.recommended_row(single["adxl345"])
        self.assertEqual(a["shaper"], "mzv")
        mzv = next(r for r in b["shapers"] if r["shaper"] == "mzv" and r["freq"] == a["freq"])
        self.assertLessEqual(mzv["figs"][0], 5.0)          # fine where it was fitted
        self.assertGreater(mzv["figs"][1], 5.5)            # not on the sensor that sees 110 Hz
        self.assertEqual(mzv["from"], ["adxl345"])
        row = self.rec(b)
        self.assertNotEqual((row["shaper"], row["freq"]), (a["shaper"], a["freq"]))
        self.assertLessEqual(max(row["figs"]), 5.5)
        self.assertLessEqual(row["vibrations_pct"], 5.5)
        # two fits of one type in one sentence are told apart by frequency
        if row["shaper"] == "mzv":
            self.assertRegex(row["why"], r"^MZV %.1f Hz leaves \d+\.\d %%; MZV \d+\.\d Hz is the "
                                         r"first type under 5 %% \(\d\.\d %%\)\.$" % a["freq"])
        self.assertTrue(b["agree"])
        self.assertFalse(b["none_good"])
        self.assertEqual([n for n in b["notes"] if "No row is good enough" in n], [])

    def test_the_firmwares_picks_are_named(self):
        single, b = self.second
        fp = b["recommend"]["firmware_picks"]
        self.assertEqual([p["chip"] for p in fp], ["adxl345", "beacon"])
        for p in fp:
            own = single[p["chip"]]["recommended"]
            self.assertEqual((p["shaper"], p["freq"]), (own["shaper"], own["freq"]))
        labels = sum(([o["label"]] + o["also"] for o in b["options"]), [])
        self.assertFalse(any(x.startswith("Lowest vibration (") for x in labels), labels)
        self.assertTrue(any(re.match(r"Best by Klipper's figure from (adxl345|beacon)", x) for x in labels), labels)

    def test_fewer_than_two_sensors_give_nothing(self):
        kf = td.kfit()
        t, xyz = sensor([(60., 0.06, 1.)], 0)
        cd = kf.psd(t, xyz)
        r = shaper_fit.fit(kf, cd, sweep_max=135., scv=5.)
        self.assertIsNone(shaper_fit.combine(kf, [{"chip": "adxl345", "cd": cd, "fit": r}]))
        self.assertIsNone(shaper_fit.combine(kf, []))


@unittest.skipUnless(HAVE_KLIPPER, "Klipper not available")
class InARun(unittest.TestCase):
    """runs.analyze_shapers on run folders."""

    @classmethod
    def setUpClass(cls):
        if td.kfit().flavour() != "klipper":
            raise unittest.SkipTest("another firmware is loaded in this process")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.meta = {"klipper_path": KLIPPER,
                    "discovery": {"limits": {"max_accel": 10000., "square_corner_velocity": 5.}}}
        one = [(60., 0.06, 1.)]

        def rec(seed, gain=1.):
            t, xyz = sensor(one, seed, gain=gain)
            return t, xyz
        info = {"fmin": 5., "fmax": 135., "hz_per_sec": 1., "accel_per_hz": 60.}

        def write(name, files):
            d = os.path.join(cls.tmp.name, "runs", name)
            os.makedirs(os.path.join(d, runs.RAW))
            for fn, axis, chip, (t, xyz) in files:
                runs.save_npz(os.path.join(d, runs.RAW, fn), {"t": t, "xyz": xyz},
                              dict(info, chip=chip, axis=axis))
            return runs.analyze_shapers(d, cls.meta, KLIPPER)
        cls.two = write("two", [("shaper_x_adxl345.npz", "x", "adxl345", rec(0)),
                                ("shaper_x_beacon.npz", "x", "beacon", rec(1, 0.8)),
                                ("shaper_y_adxl345.npz", "y", "adxl345", rec(2))])
        cls.one = write("one", [("shaper_x_adxl345.npz", "x", "adxl345", rec(0)),
                                ("shaper_y_adxl345.npz", "y", "adxl345", rec(2))])

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_only_the_axis_with_two_sensors_gets_one(self):
        self.assertIsNone(self.two["error"])
        self.assertEqual(sorted(self.two["both"]), ["x"])
        b = self.two["both"]["x"]
        self.assertEqual((b["axis"], b["chip"], b["chips"]), ("x", "both", ["adxl345", "beacon"]))
        self.assertNotIn("both_errors", self.two)
        self.assertIn("shaper_type_x: mzv", b["snippet"])
        self.assertIn("damping_ratio_x: %.3f" % b["design_damping"], b["snippet"])
        self.assertEqual(len(self.two["tests"]), 3)

    def test_one_sensor_nothing_changes(self):
        self.assertNotIn("both", self.one)
        self.assertNotIn("both_errors", self.one)
        self.assertEqual(sorted(self.one), ["agreement", "error", "tests"])
        # and the sensor's own result is the same whether or not another sensor was there
        a = runs.clean(self.one["tests"][0])
        b = runs.clean(next(t for t in self.two["tests"] if t["axis"] == "x" and t["chip"] == "adxl345"))
        self.assertEqual(a, b)

    def test_it_can_be_stored(self):
        res = runs.clean({"shaper": self.two})
        text = json.dumps(res)
        self.assertNotIn("NaN", text)
        b = json.loads(text)["shaper"]["both"]["x"]
        self.assertEqual(b["recommend"]["id"], "o0")
        self.assertNotIn("cd", b)

    def test_summary_lines(self):
        res = runs.clean({"shaper": self.two})
        lines = runs.summary_lines({}, res)
        both = [l for l in lines if "both sensors" in l]
        self.assertEqual(len(both), 1)
        self.assertRegex(both[0], r"^Shaper X \(both sensors: adxl345 \+ beacon\): recommended MZV "
                                  r"\d+\.\d Hz, \d\.\d% vibration \(\d\.\d% left at the main peak\), "
                                  r"smoothing 0\.\d+, max_accel \d+ \(each figure the worse of the "
                                  r"sensors'\); damping 0\.\d+$")
        one = runs.summary_lines({}, runs.clean({"shaper": self.one}))
        self.assertFalse(any("both sensors" in l for l in one))

    def test_report(self):
        res = runs.clean({"shaper": self.two})
        html = report_sections.sec_shaper({}, res)
        plain = re.sub(r"<[^>]+>", " ", html)
        self.assertEqual(html.count("<h3>X axis, both sensors (adxl345 + beacon)</h3>"), 1)
        self.assertLess(html.index("<h3>X axis, beacon</h3>"), html.index("<h3>X axis, both sensors"))
        self.assertIn("its figures are the worse of the sensors'", plain)
        self.assertIn("Nothing is fitted anew", plain)
        self.assertIn("the mean of the sensors'", plain)
        self.assertIn("Every row on each sensor", plain)
        self.assertIn("vibrations %, adxl345", html)
        self.assertIn("left at main peak %, beacon", html)
        self.assertIn("Klipper's own picks: adxl345 MZV", plain)
        self.assertNotIn("Y axis, both sensors", html)
        self.assertNotIn("undefined", html)
        one = report_sections.sec_shaper({}, runs.clean({"shaper": self.one}))
        self.assertNotIn("both sensors", one)

    def test_a_failure_does_not_take_the_sensor_results_with_it(self):
        real = shaper_fit.combine
        d = os.path.join(self.tmp.name, "runs", "two")
        try:
            shaper_fit.combine = lambda *a, **k: (_ for _ in ()).throw(ValueError("boom"))
            out = runs.analyze_shapers(d, self.meta, KLIPPER)
        finally:
            shaper_fit.combine = real
        self.assertEqual(len(out["tests"]), 3)
        self.assertNotIn("both", out)
        self.assertEqual(out["both_errors"], {"x": "boom"})


class StandIn:
    """A firmware whose answers are a table: combine()'s own bookkeeping."""
    by_cfg = False

    class defs:
        DEFAULT_DAMPING_RATIO = 0.1

    def __init__(self, table):
        self.table = table                  # {(sensor, shaper, Hz): (vib %, smoothing, max_accel)}

    def figure_basis(self):
        return "share", "behaviour"

    def flavour(self):
        return "klipper"

    def default_shapers(self):
        return ["zv", "mzv", "ei", "2hump_ei", "3hump_ei"]

    def impulses(self, name, freq, damping=None):
        return None                         # no main-peak figure

    def one(self, cd, name, freq, damping, scv, max_freq):
        v, sm, acc = self.table[(cd, name, freq)]
        return R(name, freq, v, sm, acc)


def stand_in_sensor(chip, peak, rows, own):
    """rows: [(shaper, Hz)]: that sensor's own fits; own: its overall pick"""
    mk = lambda n, f: {"shaper": n, "freq": f}
    return {"chip": chip, "cd": chip,
            "fit": {"main_peak": {"freq": peak}, "at_peak": {"damping": 0.05},
                    "design_damping": 0.05 if chip == "a" else 0.07, "max_freq": 200.,
                    "freqs": [5., 6.5, 8.], "shapers": [mk(*r) for r in rows],
                    "options": [], "recommended": mk(*own)}}


class NoRowGoodEnoughOnBoth(unittest.TestCase):
    def test_it_says_so(self):
        table = {("a", "mzv", 40.0): (1.0, 0.10, 6000), ("b", "mzv", 40.0): (30.0, 0.10, 6000),
                 ("a", "mzv", 90.0): (40.0, 0.02, 30000), ("b", "mzv", 90.0): (1.0, 0.02, 30000),
                 ("a", "ei", 50.0): (0.5, 0.12, 5000), ("b", "ei", 50.0): (12.0, 0.12, 5000),
                 ("a", "ei", 110.0): (33.0, 0.03, 20000), ("b", "ei", 110.0): (0.5, 0.03, 20000)}
        b = shaper_fit.combine(StandIn(table), [
            stand_in_sensor("a", 40., [("mzv", 40.0), ("ei", 50.0)], ("mzv", 40.0)),
            stand_in_sensor("b", 90., [("mzv", 90.0), ("ei", 110.0)], ("mzv", 90.0))])
        self.assertTrue(b["none_good"])
        row = next(o for o in b["options"] if o["id"] == b["recommend"]["id"])
        self.assertEqual((row["shaper"], row["freq"], row["figs"]), ("ei", 50.0, [0.5, 12.0]))
        self.assertIn("look for a mechanical cause", row["why"])
        note = [n for n in b["notes"] if n.startswith("No row is good enough on both sensors")]
        self.assertEqual(note, ["No row is good enough on both sensors: the recommended one leaves "
                                "12.0 % on the recording where it does worse. Each sensor's own card "
                                "shows what suits that sensor alone."])
        # and the peaks are far apart
        self.assertFalse(b["agree"])
        self.assertEqual(len(b["notes"]), 2)
        self.assertAlmostEqual(b["design_damping"], 0.06)
        self.assertEqual(b["recommend"]["firmware_picks"],
                         [{"chip": "a", "shaper": "mzv", "freq": 40.0},
                          {"chip": "b", "shaper": "mzv", "freq": 90.0}])

    def test_a_good_one_and_no_note(self):
        table = {("a", "mzv", 40.0): (1.0, 0.10, 6000), ("b", "mzv", 40.0): (30.0, 0.10, 6000),
                 ("a", "mzv", 42.0): (3.0, 0.09, 6500), ("b", "mzv", 42.0): (2.0, 0.09, 6500)}
        b = shaper_fit.combine(StandIn(table), [
            stand_in_sensor("a", 40., [("mzv", 40.0)], ("mzv", 40.0)),
            stand_in_sensor("b", 41., [("mzv", 42.0)], ("mzv", 42.0))])
        row = next(o for o in b["options"] if o["id"] == b["recommend"]["id"])
        self.assertEqual((row["shaper"], row["freq"], row["from"], row["own"]),
                         ("mzv", 42.0, ["b"], ["b"]))
        self.assertEqual((b["none_good"], b["agree"], b["notes"]), (False, True, []))
        self.assertEqual(row["at_peaks"], [None, None])
        self.assertIsNone(row["at_peak_pct"])

    def test_a_type_that_is_not_valid_at_the_common_damping_is_left_out(self):
        table = {("a", "mzv", 40.0): (1.0, 0.10, 6000), ("b", "mzv", 40.0): (1.0, 0.10, 6000)}
        a = stand_in_sensor("a", 40., [("mzv", 40.0), ("3hump_ei", 80.0)], ("mzv", 40.0))
        c = stand_in_sensor("b", 40., [("mzv", 40.0)], ("mzv", 40.0))
        a["fit"]["design_damping"] = c["fit"]["design_damping"] = 0.25
        b = shaper_fit.combine(StandIn(table), [a, c])
        self.assertEqual([(r["shaper"], r["freq"]) for r in b["shapers"]], [("mzv", 40.0)])


KALICO_BOTH = '''
import numpy as np
import test_shaper_damping as td
from motioncal.analysis import shaper_fit
kf = shaper_fit.KlipperFit(TREE)
def sensor(modes, seed, gain=1.):
    t, xyz = td.recording(modes, fs=3155., noise=30., seed=seed)
    return t, xyz * gain
fs, single = [], {}
with kf.reuse():
    for chip, (t, xyz) in (("adxl345", sensor([(50., 0.06, 1.)], 0)),
                           ("beacon", sensor([(51., 0.06, 1.), (95., 0.04, 0.9)], 1, 0.8))):
        cd = kf.psd(t, xyz)
        r = shaper_fit.fit(kf, cd, sweep_max=135., scv=5., printer_accel=10000.)
        single[chip] = {"rec": shaper_fit.recommended_row(r), "fw": r["recommended"], "shapers": r["shapers"]}
        fs.append({"chip": chip, "cd": cd, "fit": r})
    b = shaper_fit.combine(kf, fs, scv=5., printer_accel=10000.)
keep = ("id", "after_corner_pct", "after_corners", "shaper", "freq", "vibrations_pct", "smoothing", "max_accel", "at_peak_pct", "figs",
        "at_peaks", "from", "own", "role", "tier", "why", "label", "also", "caution")
b["options"] = [{k: o.get(k) for k in keep} for o in b["options"]]
print(json.dumps({"both": b, "single": single}))
'''


@unittest.skipUnless(HAVE_KALICO, "Kalico bleeding edge not available")
class TwoSensorsOnKalico(unittest.TestCase):
    """The same through Kalico bleeding edge's real fit, in a process of its
    own: what a row leaves after a corner decides, on both sensors."""

    @classmethod
    def setUpClass(cls):
        d = tk.in_process(KALICO, KALICO_BOTH)
        cls.b, cls.single = d["both"], d["single"]

    def test_least_smoothing_of_the_rows_good_at_both_main_peaks(self):
        b = self.b
        self.assertEqual((b["figure"], b["recommend"]["rule"]), ("score", "least_smoothing"))
        row = next(o for o in b["options"] if o["id"] == b["recommend"]["id"])
        self.assertLessEqual(max(row["after_corners"]), 5.5)
        self.assertEqual(row["after_corner_pct"], max(row["after_corners"]))
        listed = [m for _t, ms in shaper_pick.FAMILIES for m in ms]
        good = [r for r in b["shapers"] if r["shaper"] in listed and r["from"]
                and max(r["figs"]) <= 5.0
                and r["after_corner_pct"] is not None and r["after_corner_pct"] <= 4.5]
        own = b["recommend"]["firmware_pick"]
        if [row["shaper"], row["freq"]] != [own["shaper"], own["freq"]] and row["after_corner_pct"] <= 4.5:
            self.assertEqual(row["smoothing"], min(r["smoothing"] for r in good))
        self.assertIn("after a corner", row["why"])

    def test_more_robust_is_one_of_kalicos_own_picks(self):
        b = self.b
        picks = [(p["shaper"], p["freq"]) for p in b["recommend"]["firmware_picks"]]
        self.assertEqual(picks, [(self.single[c]["fw"]["shaper"], self.single[c]["fw"]["freq"])
                                 for c in ("adxl345", "beacon")])
        rob = next((o for o in b["options"] if o["role"] == "robust"), None)
        row = next(o for o in b["options"] if o["id"] == b["recommend"]["id"])
        fp = b["recommend"]["firmware_pick"]
        self.assertIn((fp["shaper"], fp["freq"]), picks)
        self.assertTrue(fp["chips"])
        if rob is not None:
            self.assertEqual((rob["shaper"], rob["freq"]), (fp["shaper"], fp["freq"]))
            self.assertIn("Kalico's own choice", rob["why"])
        elif (row["shaper"], row["freq"]) != (fp["shaper"], fp["freq"]):
            # it leaves clearly more than the recommended row
            own = next(s for s in b["shapers"] if (s["shaper"], s["freq"])
                       == (fp["shaper"], fp["freq"]))
            self.assertGreater(own["after_corner_pct"], row["after_corner_pct"] + 1.)

    def test_the_words(self):
        b = self.b
        texts = [b["recommend"]["text"], b["recommend"]["peak"]["text"]] + b["notes"]
        for o in b["options"]:
            texts += [o["label"], o["why"] or ""] + o["also"]
        for t in texts:
            self.assertIsNone(tk.WORDS.search(t), t)
        self.assertTrue(any(re.match(r"Best by Kalico's figure from ", t) for t in texts))
        for r in b["options"]:
            self.assertEqual(len(r["figs"]), 2)


class TheRealRun(unittest.TestCase):
    """The owner's Kalico printer, X and Y each recorded with an adxl345
    and a beacon (figures derived from run 20261219-184856)."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(ROOT, "tests", "data", "shaper_both_0410.json")) as f:
            cls.axes = json.load(f)["axes"]

    def run_axis(self, a, policy=None):
        rows = []
        for v in a["rows"]:
            r = R(v[0], v[1], v[2], v[3], v[4], peak=v[6], score=v[5])
            r.src, r.own = v[9], v[10]
            rows.append(r)
        curves, picks = {}, {}
        for r in rows:
            curves.setdefault(r.name, []).append(r)
            if r.src:
                picks.setdefault(r.name, []).append(r)
        fw = next(r for r in rows if [r.name, r.freq] == a["fw_pick"])
        return shaper_fit.choose(curves, {"shaper": fw.name, "freq": fw.freq},
                                 a["printer_accel"], "Kalico", type_picks=picks,
                                 at_peak=lambda r: r.peak, peak_hz=None,
                                 policy=policy or shaper_fit.score_policy())

    def test_x(self):
        a = self.axes["x"]
        o, rec = self.run_axis(a)
        row = tp.rec_row(o, rec)
        self.assertEqual([row["shaper"], row["freq"], row["at_peak_pct"], row["why"]],
                         a["rec"][:3] + a["rec"][4:])
        self.assertEqual((row["shaper"], row["freq"]), ("mzv", 68.4))    # as both sensor cards
        rob = next(x for x in o if x["role"] == "robust")
        self.assertEqual([rob["shaper"], rob["freq"]], a["robust"][:2])  # SMOOTH_ZVD_EI 72.4
        self.assertTrue(a["agree"])
        self.assertLess(a["spread_hz"], 0.5)

    def test_y(self):
        """Judged by the main peak alone (these figures are from before every
        resonance counted): SMOOTH_MZV 42.0, the adxl345's row, leaves 4.2 %
        at its own sensor's peak and 5.0 % at the beacon's: least smoothing
        of the fits at 5 % or less."""
        a = self.axes["y"]
        o, rec = self.run_axis(a)
        row = tp.rec_row(o, rec)
        self.assertEqual([row["shaper"], row["freq"], row["at_peak_pct"], row["why"]],
                         a["rec"][:3] + a["rec"][4:])
        self.assertEqual((row["shaper"], row["freq"]), ("smooth_mzv", 42.0))
        sm = next(v for v in a["rows"] if v[:2] == ["smooth_mzv", 42.0])
        self.assertEqual((sm[8], sm[6]), ([4.2, 5.0], 5.0))
        rob = next(x for x in o if x["role"] == "robust")
        self.assertEqual([rob["shaper"], rob["freq"]], ["smooth_zvd_ei", 45.0])
        self.assertTrue(a["agree"])
        self.assertAlmostEqual(a["spread_hz"], 1.1, delta=0.05)
        # every row good on one sensor only is left out: the beacon's own
        # SMOOTH_MZV 32.0 and the adxl345's MZV 51.6
        for name, freq in (("smooth_mzv", 32.0), ("mzv", 51.6)):
            v = next(x for x in a["rows"] if x[:2] == [name, freq])
            self.assertGreater(v[6], 5.5)

    def test_the_figures_are_the_worse_of_the_two(self):
        for a in self.axes.values():
            for v in a["rows"]:
                self.assertAlmostEqual(v[2], max(v[7]), delta=0.006)
                self.assertEqual(v[6], max(v[8]))
            self.assertAlmostEqual(a["damping"], sum(s[2] for s in a["sensors"]) / 2., delta=0.0002)

    def test_what_the_investigations_time_simulation_says_of_these_rows(self):
        """For the record (not MotionCal's own figure): percent of the
        ringing left on the model fitted to each sensor's recording. The
        main-peak figure is kinder to the Y rows on the beacon's model than
        the simulation is; the notes say so."""
        y = self.axes["y"]["ruler"]
        self.assertEqual(y["2hump_ei 65.8"], [2.7, 8.5])           # recommended
        self.assertEqual(y["smooth_zvd_ei 45.0"], [1.1, 2.9])      # more robust
        self.assertEqual(y["smooth_mzv 42.0"], [6.1, 10.0])        # the adxl345 card's row
        self.assertEqual(y["smooth_2hump_ei 42.5"], [2.2, 5.9])    # the beacon card's row
        x = self.axes["x"]["ruler"]
        self.assertEqual(x["mzv 68.4"], [6.1, 5.6])
        self.assertEqual(x["smooth_zvd_ei 72.4"], [1.0, 0.8])


class Words(unittest.TestCase):
    def test_labels(self):
        self.assertEqual(shaper_pick.both_label(["adxl345", "beacon"]),
                         "both sensors (adxl345 + beacon)")
        self.assertEqual(shaper_pick.both_label(["a", "b", "c"]), "all 3 sensors (a + b + c)")
        self.assertEqual(shaper_pick.AGREE_BINS, 1.5)

    def test_lines_of_a_kalico_result(self):
        b = {"chips": ["adxl345", "beacon"], "figure": "score", "fitted_by": "kalico-smooth",
             "damping": 0.0656, "notes": ["No row is good enough on both sensors: x."],
             "recommend": {"id": "o0"},
             "options": [{"id": "o0", "shaper": "2hump_ei", "freq": 65.8, "vibrations_pct": 16.63,
                          "at_peak_pct": 0.9, "smoothing": 0.1303, "max_accel": 4600}]}
        self.assertEqual(shaper_pick.both_lines("y", b), [
            "Shaper Y (both sensors: adxl345 + beacon): recommended 2HUMP_EI 65.8 Hz, 0.9% left "
            "at the main peak (Kalico score 16.63), smoothing 0.130, max_accel 4600 (each figure "
            "the worse of the sensors'); damping 0.066",
            "Shaper Y (both sensors: adxl345 + beacon): no row is good enough on both sensors: x"])
        self.assertEqual(shaper_pick.both_lines("y", {}), [])
        self.assertEqual(shaper_pick.both_lines("y", {"recommend": {"id": None}}), [])


if __name__ == "__main__":
    unittest.main()
